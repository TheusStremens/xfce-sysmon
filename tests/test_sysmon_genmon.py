"""Tests for sysmon_genmon."""

from __future__ import annotations

import html
import json
import re
import time
from pathlib import Path

import pytest

import sysmon_genmon as sm

GIB = 1024**3

PROC_STAT_TEXT = """\
cpu  100 0 100 700 100 0 0 0 0 0
cpu0 50 0 50 350 50 0 0 0 0 0
cpu1 50 0 50 350 50 0 0 0 0 0
intr 12345
ctxt 67890
"""

PROC_STAT_LATER = """\
cpu  200 0 200 900 100 0 0 0 0 0
cpu0 150 0 150 350 50 0 0 0 0 0
cpu1 50 0 50 450 50 0 0 0 0 0
intr 12345
"""

MEMINFO_TEXT = """\
MemTotal:       16000000 kB
MemFree:         2000000 kB
MemAvailable:    6000000 kB
Buffers:          500000 kB
Cached:          4000000 kB
SwapCached:            0 kB
SReclaimable:     500000 kB
SwapTotal:       2000000 kB
SwapFree:        1500000 kB
"""


def visible_text(markup: str) -> str:
    """Return the text a Pango markup string displays."""
    return html.unescape(re.sub(r"<[^>]+>", "", markup))


def make_memory(
    swap_total: int = 2 * GIB, swap_free: int = GIB
) -> sm.MemoryInfo:
    """Build a MemoryInfo with 16 GiB total and 6 GiB available."""
    return sm.MemoryInfo(
        total=16 * GIB,
        available=6 * GIB,
        cache=5 * GIB,
        swap_total=swap_total,
        swap_free=swap_free,
    )


# ─── /proc parsing ──────────────────────────────────────────────────────────


def test_parse_cpu_times_reads_total_and_cores() -> None:
    """Busy time excludes idle and iowait; non-CPU lines are ignored."""
    sample = sm.parse_cpu_times(PROC_STAT_TEXT)
    assert set(sample) == {"cpu", "cpu0", "cpu1"}
    assert sample["cpu"] == sm.CpuTimes(busy=200, total=1000)
    assert sample["cpu0"] == sm.CpuTimes(busy=100, total=500)


def test_compute_usage_between_samples() -> None:
    """Usage is the busy share of the elapsed ticks."""
    usage = sm.compute_usage(
        sm.parse_cpu_times(PROC_STAT_TEXT),
        sm.parse_cpu_times(PROC_STAT_LATER),
    )
    assert usage == {"cpu": 50.0, "cpu0": 100.0, "cpu1": 0.0}


def test_compute_usage_handles_no_elapsed_time_and_new_cpus() -> None:
    """No elapsed ticks give 0 %; CPUs new in the later sample are skipped."""
    old = {"cpu": sm.CpuTimes(10, 100)}
    new = {"cpu": sm.CpuTimes(10, 100), "cpu0": sm.CpuTimes(5, 50)}
    assert sm.compute_usage(old, new) == {"cpu": 0.0}


def test_memory_info_parse() -> None:
    """Values are converted to bytes and cache sums its three fields."""
    memory = sm.MemoryInfo.parse(MEMINFO_TEXT)
    assert memory.total == 16_000_000 * 1024
    assert memory.used == 10_000_000 * 1024
    assert memory.cache == 5_000_000 * 1024
    assert memory.swap_used == 500_000 * 1024


def test_memory_info_parse_requires_mem_available() -> None:
    """A /proc/meminfo without MemAvailable is rejected."""
    with pytest.raises(KeyError):
        sm.MemoryInfo.parse("MemTotal: 1000 kB\n")


# ─── State file ─────────────────────────────────────────────────────────────


def test_sample_round_trip(tmp_path: Path) -> None:
    """A saved sample loads back unchanged."""
    path = tmp_path / "state.json"
    sample = sm.parse_cpu_times(PROC_STAT_TEXT)
    sm.save_sample(path, sample, now=1000.0)
    assert sm.load_previous_sample(path, now=1001.0) == sample


def test_stale_sample_is_ignored(tmp_path: Path) -> None:
    """Samples older than STATE_MAX_AGE are discarded."""
    path = tmp_path / "state.json"
    sm.save_sample(path, sm.parse_cpu_times(PROC_STAT_TEXT), now=1000.0)
    later = 1000.0 + sm.STATE_MAX_AGE + 1
    assert sm.load_previous_sample(path, now=later) is None


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        "[]",
        '{"time": "yesterday", "cpu": {}}',
        '{"time": 1000, "cpu": {"cpu": [1, 2, 3]}}',
        '{"time": 1000, "cpu": {"cpu": ["a", "b"]}}',
    ],
)
def test_malformed_state_is_ignored(tmp_path: Path, content: str) -> None:
    """Any unexpected state file content is treated as no sample."""
    path = tmp_path / "state.json"
    path.write_text(content, encoding="utf-8")
    assert sm.load_previous_sample(path, now=1001.0) is None


def test_missing_state_is_ignored(tmp_path: Path) -> None:
    """A missing state file is treated as no sample."""
    assert sm.load_previous_sample(tmp_path / "missing", now=1.0) is None


def test_save_sample_ignores_unwritable_path(tmp_path: Path) -> None:
    """Failing to save is silent."""
    sm.save_sample(tmp_path / "no" / "dir" / "state.json", {}, now=1.0)


# ─── Colors ─────────────────────────────────────────────────────────────────


def test_hex_to_rgb() -> None:
    """Hex colors convert to 0-255 channels."""
    assert sm.hex_to_rgb("#ff8000") == (255, 128, 0)


def test_blend() -> None:
    """Blending interpolates each channel."""
    assert sm.blend("#000000", "#ffffff", 0.0) == "#000000"
    assert sm.blend("#000000", "#ffffff", 1.0) == "#ffffff"
    assert sm.blend("#000000", "#ffffff", 0.5) == "#808080"


def test_gradient_color_hits_stops_and_clamps() -> None:
    """Gradient mode returns the stop colors and clamps out-of-range input."""
    first, middle, last = (color for _, color in sm.GRADIENT)
    assert sm.color_for(0) == first
    assert sm.color_for(50) == middle
    assert sm.color_for(100) == last
    assert sm.color_for(-10) == first
    assert sm.color_for(250) == last


def test_steps_color(monkeypatch: pytest.MonkeyPatch) -> None:
    """Steps mode returns the color of the band the value falls in."""
    monkeypatch.setattr(sm, "COLOR_MODE", "steps")
    low, medium, high = (color for _, color in sm.STEPS)
    assert sm.color_for(10) == low
    assert sm.color_for(60) == medium
    assert sm.color_for(95) == high
    assert sm.color_for(100) == high


# ─── Rendering ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize("percent", [0, 0.5, 12.5, 33, 50, 99, 100, 150])
@pytest.mark.parametrize("width", [1, 6, 10])
def test_bar_has_fixed_width(percent: float, width: int) -> None:
    """The bar always shows exactly `width` characters."""
    assert len(visible_text(sm.render_bar(percent, width))) == width


def test_bar_fill() -> None:
    """Full, empty and partial bars use the expected blocks."""
    assert visible_text(sm.render_bar(100, 4)) == "████"
    assert visible_text(sm.render_bar(0, 4)) == "████"  # all in empty color
    assert sm.BAR_EMPTY_COLOR not in sm.render_bar(100, 4)
    assert visible_text(sm.render_bar(25, 2)) == "▌█"


@pytest.mark.parametrize(
    ("size", "expected"),
    [
        (0, "0M"),
        (512 * 1024**2, "512M"),
        (GIB, "1.0G"),
        (5 * GIB // 2, "2.5G"),
    ],
)
def test_format_size(size: int, expected: str) -> None:
    """Sizes below 1 GiB use M, others G with one decimal."""
    assert sm.format_size(size) == expected


def test_render_usage() -> None:
    """Usage renders as `icon used/total (percent)`."""
    text = visible_text(sm.render_usage("R", 4 * GIB, 16 * GIB))
    assert text == "R 4.0G/16.0G (25%)"


def test_render_usage_with_zero_total() -> None:
    """A zero total does not divide by zero."""
    assert visible_text(sm.render_usage("S", 0, 0)) == "S 0M/0M (0%)"


@pytest.mark.parametrize(
    ("mode", "swap_free", "expected"),
    [
        ("auto", GIB, True),
        ("auto", 2 * GIB, False),
        ("always", 2 * GIB, True),
        ("never", GIB, False),
    ],
)
def test_should_show_swap(
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    swap_free: int,
    expected: bool,
) -> None:
    """SHOW_SWAP decides whether swap appears on the panel."""
    monkeypatch.setattr(sm, "SHOW_SWAP", mode)
    assert sm.should_show_swap(make_memory(swap_free=swap_free)) is expected


def test_swap_hidden_without_swap(monkeypatch: pytest.MonkeyPatch) -> None:
    """Systems without swap never show it."""
    monkeypatch.setattr(sm, "SHOW_SWAP", "always")
    memory = make_memory(swap_total=0, swap_free=0)
    assert sm.should_show_swap(memory) is False


def test_render_panel() -> None:
    """The panel shows the CPU bar and percent, memory and swap."""
    text = visible_text(sm.render_panel({"cpu": 42.0}, make_memory()))
    assert f"{sm.ICON_CPU} " in text
    assert " 42%" in text
    assert f"{sm.ICON_RAM} 10.0G/16.0G (62%)" in text
    assert f"{sm.ICON_SWAP} 1.0G/2.0G (50%)" in text


def test_core_grid_uses_two_columns_for_many_cores() -> None:
    """More than eight cores are split into two columns, sorted by number."""
    cpu = {f"cpu{index}": float(index) for index in range(12)}
    cpu["cpu"] = 5.0
    lines = [visible_text(line) for line in sm.render_core_grid(cpu)]
    assert len(lines) == 6
    assert lines[0].split()[0] == "0"
    assert lines[0].split()[3] == "6"


def test_render_tooltip_sections() -> None:
    """The tooltip lists CPU, memory and swap sections."""
    tooltip = visible_text(
        sm.render_tooltip({"cpu": 7.0, "cpu0": 7.0}, make_memory())
    )
    assert tooltip.startswith("CPU  7%")
    assert "Memory  10.0G used of 16.0G" in tooltip
    assert "Swap  1.0G used of 2.0G" in tooltip


# ─── End to end ─────────────────────────────────────────────────────────────


@pytest.fixture(name="fake_proc")
def fixture_fake_proc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the script at fake /proc files and a temporary state file."""
    stat = tmp_path / "stat"
    stat.write_text(PROC_STAT_LATER, encoding="utf-8")
    meminfo = tmp_path / "meminfo"
    meminfo.write_text(MEMINFO_TEXT, encoding="utf-8")
    loadavg = tmp_path / "loadavg"
    loadavg.write_text("0.50 0.40 0.30 1/100 1234\n", encoding="utf-8")
    state = tmp_path / "state.json"
    monkeypatch.setattr(sm, "PROC_STAT", stat)
    monkeypatch.setattr(sm, "PROC_MEMINFO", meminfo)
    monkeypatch.setattr(sm, "PROC_LOADAVG", loadavg)
    monkeypatch.setattr(sm, "STATE_FILE", state)
    return tmp_path


def test_build_output_uses_previous_sample(fake_proc: Path) -> None:
    """With a saved sample, usage is measured against it."""
    state = fake_proc / "state.json"
    sm.save_sample(state, sm.parse_cpu_times(PROC_STAT_TEXT), time.time())
    output = sm.build_output()
    assert output.startswith("<txt>")
    assert " 50%" in visible_text(output.splitlines()[0])
    assert "<tool>" in output
    assert "Load  0.50  0.40  0.30" in visible_text(output)
    assert f"<txtclick>{sm.CLICK_COMMAND}</txtclick>" in output
    saved = json.loads(state.read_text(encoding="utf-8"))
    assert saved["cpu"]["cpu"] == [400, 1400]


def test_first_run_takes_short_sample(
    fake_proc: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without a saved sample, the script waits briefly and measures."""
    delays: list[float] = []
    monkeypatch.setattr(time, "sleep", delays.append)
    sm.build_output()
    assert delays == [sm.FIRST_SAMPLE_DELAY]
    assert (fake_proc / "state.json").exists()


def test_main_reports_errors_on_panel(
    fake_proc: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Errors appear on the panel, escaped, and the exit status stays 0."""
    monkeypatch.setattr(sm, "PROC_MEMINFO", fake_proc / "missing<file>")
    assert sm.main() == 0
    output = capsys.readouterr().out
    assert "<txt>sysmon error</txt>" in output
    assert "FileNotFoundError" in output
    assert "&lt;file&gt;" in output
