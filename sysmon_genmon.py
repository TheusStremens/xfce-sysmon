#!/usr/bin/env python3
"""System monitor for the Xfce Generic Monitor (genmon) panel plugin.

The script prints one genmon item that shows CPU, memory and swap usage::

    <cpu> [██████░░░░] 58%  <ram> 5.2G/15.5G (34%)  <swap> 0.3G/2.0G (15%)

* The CPU bar fills from left to right with the total CPU usage and its
  color follows the load (green, then yellow, then red).
* Memory and swap are shown as ``used/total (percent)``; the percentage
  uses the same color scale.
* Hovering shows a tooltip with per-core usage, the load average and
  memory details. Clicking runs :data:`CLICK_COMMAND`.

genmon starts the script once per refresh period, so the CPU usage is the
difference between the counters of this run and those of the previous run,
which are kept in a small JSON file under ``$XDG_RUNTIME_DIR``.

Setup:
    1. ``sudo apt install xfce4-genmon-plugin``
    2. ``make install`` (copies this script to ``~/.local/bin``).
    3. Add a *Generic Monitor* item to the panel and, in its properties,
       set *Command* to the installed script, untick *Label* and set
       *Period* to 1 or 2 seconds. See README.md for details.

Customization:
    Edit the constants in the *Settings* section below. The icons need a
    Nerd Font (https://www.nerdfonts.com) installed and named in
    :data:`FONT`.

Output format:
    genmon reads the tags ``<txt>`` (panel text, Pango markup),
    ``<tool>`` (tooltip, Pango markup) and ``<txtclick>`` (command run on
    click) from standard output.
"""

from __future__ import annotations

import html
import json
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal, NamedTuple

__all__ = ["main"]
__version__ = "1.0.0"

# ─── Settings ───────────────────────────────────────────────────────────────

ColorMode = Literal["gradient", "steps"]
SwapDisplay = Literal["always", "never", "auto"]

#: Font family used for the panel text and tooltip; must be a Nerd Font.
FONT: Final = "JetBrainsMono Nerd Font"
#: Font size in points, or ``None`` to keep the panel's default size.
FONT_SIZE: Final[float | None] = None
#: Font weight (for example ``"bold"`` or ``"normal"``), or ``None`` to
#: keep the panel default.
FONT_WEIGHT: Final[str | None] = "bold"
#: Color of labels and values, or ``None`` to keep the panel theme color.
TEXT_COLOR: Final[str | None] = None

ICON_CPU: Final = ""  # nf-oct-cpu
ICON_RAM: Final = "\U000f035b"  # nf-md-memory
ICON_SWAP: Final = "\U000f04e1"  # nf-md-swap_horizontal

#: Width of the CPU bar on the panel, in characters.
BAR_WIDTH: Final = 10
#: Width of each per-core bar in the tooltip, in characters.
TOOLTIP_BAR_WIDTH: Final = 6
#: Color of the unfilled part of the bars.
BAR_EMPTY_COLOR: Final = "#3a3a3a"

#: ``"gradient"`` blends smoothly between the :data:`GRADIENT` stops;
#: ``"steps"`` uses one color per :data:`STEPS` band.
COLOR_MODE: Final[ColorMode] = "gradient"
#: Color stops as ``(percent, "#rrggbb")``, sorted by percent.
GRADIENT: Final = ((0.0, "#7fbf5a"), (50.0, "#e5c07b"), (100.0, "#e06c75"))
#: Bands as ``(upper limit percent, "#rrggbb")``, sorted by limit.
STEPS: Final = ((50.0, "#7fbf5a"), (80.0, "#e5c07b"), (100.0, "#e06c75"))

#: Whether to color the memory and swap percentages by usage.
COLOR_PERCENT_TEXT: Final = True
#: Text placed between the CPU, memory and swap sections.
SEPARATOR: Final = "  "
#: When to show swap: always, never, or only while some swap is in use.
SHOW_SWAP: Final[SwapDisplay] = "auto"
#: Command run when the item is clicked, or ``None`` for no action.
CLICK_COMMAND: Final[str | None] = "xfce4-taskmanager"

# ─── Internals ──────────────────────────────────────────────────────────────

PROC_STAT: Final = Path("/proc/stat")
PROC_MEMINFO: Final = Path("/proc/meminfo")
PROC_LOADAVG: Final = Path("/proc/loadavg")

STATE_FILE: Final = Path(
    os.environ.get("XDG_RUNTIME_DIR") or "/tmp",
    f"sysmon-genmon-{os.getuid()}.json",
)
#: Samples older than this, in seconds, are discarded and re-measured.
STATE_MAX_AGE: Final = 30.0
#: Length of the sample taken when there is no usable previous sample.
FIRST_SAMPLE_DELAY: Final = 0.25

#: Block characters filled by 0/8 up to 7/8 of their width.
PARTIAL_BLOCKS: Final = " ▏▎▍▌▋▊▉"
FULL_BLOCK: Final = "█"

TOTAL_CPU: Final = "cpu"
GIB: Final = 1024**3
MIB: Final = 1024**2
PANGO_SCALE: Final = 1024


class CpuTimes(NamedTuple):
    """Cumulative CPU time of one CPU line of ``/proc/stat``, in ticks."""

    busy: int
    total: int


CpuSample = dict[str, CpuTimes]


@dataclass(frozen=True)
class MemoryInfo:
    """Memory figures read from ``/proc/meminfo``, in bytes."""

    total: int
    available: int
    cache: int
    swap_total: int
    swap_free: int

    @property
    def used(self) -> int:
        """Memory in use by applications (total minus available)."""
        return self.total - self.available

    @property
    def swap_used(self) -> int:
        """Swap space in use."""
        return self.swap_total - self.swap_free

    @classmethod
    def parse(cls, text: str) -> MemoryInfo:
        """Build a :class:`MemoryInfo` from the text of ``/proc/meminfo``.

        Args:
            text: Contents of ``/proc/meminfo``.

        Returns:
            The parsed memory figures.

        Raises:
            KeyError: If ``MemTotal`` or ``MemAvailable`` is missing.
        """
        fields: dict[str, int] = {}
        for line in text.splitlines():
            key, _, rest = line.partition(":")
            value = rest.split()
            if value:
                fields[key] = int(value[0]) * 1024  # kB to bytes
        return cls(
            total=fields["MemTotal"],
            available=fields["MemAvailable"],
            cache=(
                fields.get("Cached", 0)
                + fields.get("Buffers", 0)
                + fields.get("SReclaimable", 0)
            ),
            swap_total=fields.get("SwapTotal", 0),
            swap_free=fields.get("SwapFree", 0),
        )


# ─── CPU usage ──────────────────────────────────────────────────────────────


def parse_cpu_times(text: str) -> CpuSample:
    """Parse the ``cpu`` and ``cpuN`` lines of ``/proc/stat``.

    Args:
        text: Contents of ``/proc/stat``.

    Returns:
        Cumulative busy and total ticks, keyed by line name
        (``"cpu"`` for all CPUs, ``"cpu0"``, ``"cpu1"``, ... per core).
    """
    sample: CpuSample = {}
    for line in text.splitlines():
        if not line.startswith("cpu"):
            break
        name, *fields = line.split()
        # user nice system idle iowait irq softirq steal; guest time is
        # already counted in user and nice, so it is left out.
        ticks = [int(field) for field in fields[:8]]
        idle = sum(ticks[3:5])
        total = sum(ticks)
        sample[name] = CpuTimes(busy=total - idle, total=total)
    return sample


def compute_usage(previous: CpuSample, current: CpuSample) -> dict[str, float]:
    """Compute the usage of each CPU between two samples.

    Args:
        previous: The older sample.
        current: The newer sample.

    Returns:
        Usage in percent (0 to 100) for every CPU present in both samples.
    """
    usage: dict[str, float] = {}
    for name, now in current.items():
        before = previous.get(name)
        if before is None:
            continue
        elapsed = now.total - before.total
        busy = now.busy - before.busy
        usage[name] = 100.0 * busy / elapsed if elapsed > 0 else 0.0
    return usage


def load_previous_sample(path: Path, now: float) -> CpuSample | None:
    """Load the sample saved by the previous run.

    Args:
        path: The state file.
        now: Current time, as returned by :func:`time.time`.

    Returns:
        The saved sample, or ``None`` if it is missing, unreadable,
        malformed or older than :data:`STATE_MAX_AGE`.
    """
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(state, dict):
        return None
    saved_at = state.get("time")
    cpus = state.get("cpu")
    if not isinstance(saved_at, (int, float)) or not isinstance(cpus, dict):
        return None
    if not 0 < now - saved_at < STATE_MAX_AGE:
        return None
    sample: CpuSample = {}
    for name, ticks in cpus.items():
        if not (
            isinstance(ticks, list)
            and len(ticks) == 2
            and all(isinstance(tick, int) for tick in ticks)
        ):
            return None
        sample[str(name)] = CpuTimes(*ticks)
    return sample


def save_sample(path: Path, sample: CpuSample, now: float) -> None:
    """Save a sample for the next run, replacing the state file atomically.

    Failures are ignored: the next run then takes a fresh sample instead.

    Args:
        path: The state file.
        sample: The sample to save.
        now: Time the sample was taken, as returned by :func:`time.time`.
    """
    state = {"time": now, "cpu": {k: list(v) for k, v in sample.items()}}
    temporary = path.with_name(path.name + ".tmp")
    try:
        temporary.write_text(json.dumps(state), encoding="utf-8")
        temporary.replace(path)
    except OSError:
        pass


def measure_cpu_usage() -> dict[str, float]:
    """Measure CPU usage since the previous run.

    When no recent previous sample exists (first run, or the panel was
    paused), a short sample of :data:`FIRST_SAMPLE_DELAY` seconds is taken.

    Returns:
        Usage in percent, keyed as in :func:`parse_cpu_times`.
    """
    now = time.time()
    current = parse_cpu_times(PROC_STAT.read_text(encoding="utf-8"))
    previous = load_previous_sample(STATE_FILE, now)
    if previous is None:
        time.sleep(FIRST_SAMPLE_DELAY)
        previous = current
        current = parse_cpu_times(PROC_STAT.read_text(encoding="utf-8"))
        now = time.time()
    save_sample(STATE_FILE, current, now)
    return compute_usage(previous, current)


# ─── Colors ─────────────────────────────────────────────────────────────────


def hex_to_rgb(color: str) -> tuple[int, int, int]:
    """Convert ``"#rrggbb"`` to a tuple of red, green and blue (0 to 255)."""
    value = int(color.lstrip("#"), 16)
    return (value >> 16) & 0xFF, (value >> 8) & 0xFF, value & 0xFF


def blend(start: str, end: str, fraction: float) -> str:
    """Blend two ``"#rrggbb"`` colors.

    Args:
        start: Color returned for ``fraction == 0``.
        end: Color returned for ``fraction == 1``.
        fraction: Position between the two colors, from 0 to 1.

    Returns:
        The blended color as ``"#rrggbb"``.
    """
    channels = (
        round(a + (b - a) * fraction)
        for a, b in zip(hex_to_rgb(start), hex_to_rgb(end))
    )
    return "#" + "".join(f"{channel:02x}" for channel in channels)


def color_for(percent: float) -> str:
    """Return the color for a usage percentage, following :data:`COLOR_MODE`.

    Args:
        percent: Usage in percent; values outside 0 to 100 are clamped.

    Returns:
        The color as ``"#rrggbb"``.
    """
    percent = clamp_percent(percent)
    if COLOR_MODE == "steps":
        for limit, color in STEPS:
            if percent < limit:
                return color
        return STEPS[-1][1]
    for (low, low_color), (high, high_color) in zip(GRADIENT, GRADIENT[1:]):
        if percent <= high:
            span = high - low
            fraction = (percent - low) / span if span > 0 else 0.0
            return blend(low_color, high_color, fraction)
    return GRADIENT[-1][1]


def clamp_percent(percent: float) -> float:
    """Clamp a percentage to the range 0 to 100."""
    return max(0.0, min(100.0, percent))


# ─── Rendering ──────────────────────────────────────────────────────────────


def colored(text: str, color: str, background: str | None = None) -> str:
    """Wrap text in a Pango ``<span>`` with the given colors.

    Args:
        text: Text to color; it must already be valid Pango markup.
        color: Foreground color.
        background: Background color, or ``None`` to keep it transparent.

    Returns:
        The Pango markup.
    """
    attributes = f'foreground="{color}"'
    if background is not None:
        attributes += f' background="{background}"'
    return f"<span {attributes}>{text}</span>"


def render_bar(percent: float, width: int) -> str:
    """Render a horizontal bar with a resolution of 1/8 of a character.

    Args:
        percent: How full the bar is, in percent.
        width: Width of the bar, in characters.

    Returns:
        The bar as Pango markup, colored by :func:`color_for`.
    """
    color = color_for(percent)
    eighths = round(clamp_percent(percent) / 100 * width * 8)
    full, remainder = divmod(eighths, 8)
    markup = colored(FULL_BLOCK * full, color) if full else ""
    if full < width:
        empty = width - full - 1
        if remainder:
            markup += colored(
                PARTIAL_BLOCKS[remainder], color, background=BAR_EMPTY_COLOR
            )
        else:
            empty += 1
        markup += colored(FULL_BLOCK * empty, BAR_EMPTY_COLOR)
    return markup


def format_size(size: int) -> str:
    """Format a size in bytes as ``"5.2G"``, or ``"512M"`` below 1 GiB."""
    if size >= GIB:
        return f"{size / GIB:.1f}G"
    return f"{size / MIB:.0f}M"


def render_usage(icon: str, used: int, total: int) -> str:
    """Render ``icon used/total (percent)`` as Pango markup.

    Args:
        icon: Icon placed before the figures.
        used: Amount in use, in bytes.
        total: Total amount, in bytes.

    Returns:
        The Pango markup.
    """
    percent = 100.0 * used / total if total else 0.0
    percent_text = f"({percent:.0f}%)"
    if COLOR_PERCENT_TEXT:
        percent_text = colored(percent_text, color_for(percent))
    return f"{icon} {format_size(used)}/{format_size(total)} {percent_text}"


def should_show_swap(memory: MemoryInfo) -> bool:
    """Decide whether swap appears on the panel, following SHOW_SWAP."""
    if memory.swap_total == 0 or SHOW_SWAP == "never":
        return False
    return SHOW_SWAP == "always" or memory.swap_used > 0


def font_attributes() -> str:
    """Return the Pango ``<span>`` attributes for the configured font."""
    attributes = f'font_family="{FONT}"'
    if FONT_SIZE is not None:
        attributes += f' size="{round(FONT_SIZE * PANGO_SCALE)}"'
    if FONT_WEIGHT is not None:
        attributes += f' font_weight="{FONT_WEIGHT}"'
    if TEXT_COLOR is not None:
        attributes += f' foreground="{TEXT_COLOR}"'
    return attributes


def render_panel(cpu: dict[str, float], memory: MemoryInfo) -> str:
    """Render the panel text.

    Args:
        cpu: CPU usage, as returned by :func:`measure_cpu_usage`.
        memory: Current memory figures.

    Returns:
        The panel text as Pango markup.
    """
    total = cpu.get(TOTAL_CPU, 0.0)
    sections = [
        f"{ICON_CPU} {render_bar(total, BAR_WIDTH)} "
        + colored(f"{total:.0f}%", color_for(total)),
        render_usage(ICON_RAM, memory.used, memory.total),
    ]
    if should_show_swap(memory):
        sections.append(
            render_usage(ICON_SWAP, memory.swap_used, memory.swap_total)
        )
    return f"<span {font_attributes()}>{SEPARATOR.join(sections)}</span>"


def render_core_grid(cpu: dict[str, float]) -> list[str]:
    """Render per-core usage as lines of a one- or two-column grid.

    Args:
        cpu: CPU usage, as returned by :func:`measure_cpu_usage`.

    Returns:
        One line of Pango markup per grid row.
    """
    cores = sorted(
        (int(name[3:]), usage)
        for name, usage in cpu.items()
        if name != TOTAL_CPU
    )
    columns = 2 if len(cores) > 8 else 1
    rows = -(-len(cores) // columns)  # ceiling division
    lines = []
    for row in range(rows):
        cells = [
            f"{index:>2} {render_bar(usage, TOOLTIP_BAR_WIDTH)} {usage:3.0f}%"
            for index, usage in cores[row::rows]
        ]
        lines.append("   ".join(cells))
    return lines


def render_tooltip(cpu: dict[str, float], memory: MemoryInfo) -> str:
    """Render the tooltip with per-core usage, load and memory details.

    Args:
        cpu: CPU usage, as returned by :func:`measure_cpu_usage`.
        memory: Current memory figures.

    Returns:
        The tooltip as Pango markup.
    """
    lines = [f"<b>CPU</b>  {cpu.get(TOTAL_CPU, 0.0):.0f}%"]
    lines += render_core_grid(cpu)
    try:
        load = PROC_LOADAVG.read_text(encoding="utf-8").split()[:3]
    except OSError:
        load = []
    if load:
        lines += ["", "<b>Load</b>  " + "  ".join(load)]
    lines += [
        "",
        f"<b>Memory</b>  {format_size(memory.used)} used"
        f" of {format_size(memory.total)}",
        f"  cache/buffers {format_size(memory.cache)}"
        f"   available {format_size(memory.available)}",
    ]
    if memory.swap_total:
        lines.append(
            f"<b>Swap</b>  {format_size(memory.swap_used)} used"
            f" of {format_size(memory.swap_total)}"
        )
    return f'<span font_family="{FONT}">' + "\n".join(lines) + "</span>"


def build_output() -> str:
    """Measure the system and build the complete genmon output.

    Returns:
        The genmon tags, one per line.
    """
    cpu = measure_cpu_usage()
    memory = MemoryInfo.parse(PROC_MEMINFO.read_text(encoding="utf-8"))
    output = [
        f"<txt>{render_panel(cpu, memory)}</txt>",
        f"<tool>{render_tooltip(cpu, memory)}</tool>",
    ]
    if CLICK_COMMAND is not None:
        output.append(f"<txtclick>{CLICK_COMMAND}</txtclick>")
    return "\n".join(output)


def main() -> int:
    """Print the genmon output.

    Any error is reported on the panel instead of leaving it blank, and
    the exit status stays 0 so that genmon still shows that message.

    Returns:
        The exit status.
    """
    try:
        print(build_output())
    # The panel is the only place the user sees errors, so catch them all.
    except Exception as error:  # pylint: disable=broad-exception-caught
        print("<txt>sysmon error</txt>")
        message = html.escape(f"{type(error).__name__}: {error}")
        print(f"<tool>{message}</tool>")
    return 0


if __name__ == "__main__":
    sys.exit(main())
