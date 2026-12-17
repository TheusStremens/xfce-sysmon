# xfce-sysmon

[![CI](https://github.com/TheusStremens/xfce-sysmon/actions/workflows/ci.yml/badge.svg)](https://github.com/TheusStremens/xfce-sysmon/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)

A compact CPU, memory and swap monitor for the Xfce panel, built on the
[Generic Monitor (genmon)](https://docs.xfce.org/panel-plugins/xfce4-genmon-plugin/start)
plugin. It replaces the CPU Graph and System Load plugins with one readable,
fully customizable item.

![Panel item and tooltip](docs/screenshot.png)

## Features

- **CPU bar**: a horizontal bar that fills from left to right with total CPU
  usage, with 1/8-character resolution. Its color follows the load, as a
  smooth green → yellow → red gradient or as fixed steps.
- **Memory and swap**: shown as `used/total (percent)`, with the percentage
  colored by usage. Swap is hidden while it is unused.
- **Tooltip**: per-core usage bars, load average, cache/buffers and available
  memory.
- **Click action**: opens a task manager (`xfce4-taskmanager` by default).
- **Nerd Font icons**, bold text, and configurable colors, font, spacing and
  widths.
- **Light**: one Python file, no dependencies beyond the standard library;
  each refresh takes about 20 ms.

## Requirements

- Xfce panel with the genmon plugin (`xfce4-genmon-plugin`)
- Python 3.10 or newer
- Linux (the script reads `/proc`)
- A [Nerd Font](https://www.nerdfonts.com/) for the icons. The default is
  JetBrainsMono Nerd Font; any other works if you set `FONT`.

## Installation

1. Install the genmon plugin:

   ```bash
   sudo apt install xfce4-genmon-plugin
   ```

2. Clone the repository and install the script to `~/.local/bin`:

   ```bash
   git clone https://github.com/TheusStremens/xfce-sysmon.git
   cd xfce-sysmon
   make install
   ```

   This installs it as `~/.local/bin/sysmon-genmon`. Use
   `make install BINDIR=/some/other/dir` to choose another folder.

3. Add it to the panel: right-click the panel → **Panel → Add New Items…**
   → **Generic Monitor**. Then right-click the new item → **Properties** and
   set:

   | Field   | Value                                     |
   | ------- | ----------------------------------------- |
   | Command | `/home/<you>/.local/bin/sysmon-genmon`    |
   | Label   | unticked                                  |
   | Period  | `1` or `2` seconds                        |

To remove it, delete the panel item and run `make uninstall`.

## Configuration

Settings are constants at the top of
[`sysmon_genmon.py`](sysmon_genmon.py). Edit them, then run
`make install` again; the panel picks up the change at the next refresh.

| Setting              | Default                     | Description                                                |
| -------------------- | --------------------------- | ---------------------------------------------------------- |
| `FONT`               | `"JetBrainsMono Nerd Font"` | Font family; must be a Nerd Font for the icons.            |
| `FONT_SIZE`          | `None`                      | Size in points, or `None` for the panel default.           |
| `FONT_WEIGHT`        | `"bold"`                    | Pango weight such as `"bold"` or `"normal"`, or `None`.    |
| `TEXT_COLOR`         | `None`                      | Text color such as `"#dddddd"`, or `None` for the theme.   |
| `ICON_CPU`, `ICON_RAM`, `ICON_SWAP` | Nerd Font glyphs | Icons placed before each section.                     |
| `BAR_WIDTH`          | `10`                        | CPU bar width on the panel, in characters.                 |
| `TOOLTIP_BAR_WIDTH`  | `6`                         | Width of the per-core bars in the tooltip.                 |
| `BAR_EMPTY_COLOR`    | `"#3a3a3a"`                 | Color of the unfilled part of the bars.                    |
| `COLOR_MODE`         | `"gradient"`                | `"gradient"` (smooth) or `"steps"` (fixed bands).          |
| `GRADIENT`           | green, yellow, red          | Color stops as `(percent, "#rrggbb")`.                     |
| `STEPS`              | 50 %, 80 %, 100 %           | Bands as `(upper limit percent, "#rrggbb")`.               |
| `COLOR_PERCENT_TEXT` | `True`                      | Color the memory and swap percentages by usage.            |
| `SEPARATOR`          | two spaces                  | Text between the CPU, memory and swap sections.            |
| `SHOW_SWAP`          | `"auto"`                    | `"always"`, `"never"`, or `"auto"` (only while in use).    |
| `CLICK_COMMAND`      | `"xfce4-taskmanager"`       | Command run on click, or `None`.                           |

You can look up other icons in the
[Nerd Fonts cheat sheet](https://www.nerdfonts.com/cheat-sheet).

## How it works

genmon runs the script once per period and reads three tags from its output:
`<txt>` for the panel text, `<tool>` for the tooltip (both in
[Pango markup](https://docs.gtk.org/Pango/pango_markup.html)) and
`<txtclick>` for the click command.

CPU usage comes from the counters in `/proc/stat`. Because each run is a new
process, the script stores the counters in
`$XDG_RUNTIME_DIR/sysmon-genmon-<uid>.json` and reports the usage since the
previous run. On the first run, or after a pause longer than 30 seconds, it
takes a 0.25-second sample instead. Memory figures come from
`/proc/meminfo`: used memory is `MemTotal − MemAvailable`, which matches what
most task managers show.

## Troubleshooting

- **Icons show as empty boxes**: the font in `FONT` is not installed or is
  not a Nerd Font. Check the exact family name with
  `fc-list : family | grep -i nerd`.
- **The panel shows `sysmon error`**: hover over it to see the error message.
- **The text keeps the theme's weight**: some fonts only ship a few weights;
  check that the font has the style set in `FONT_WEIGHT`.
- **Nothing changes after editing**: edit the source and run `make install`
  again, or point genmon's Command at your clone directly.

## Development

```bash
make dev      # create .venv with the development tools
make check    # black, flake8, mypy --strict, pylint, and pytest with coverage
make format   # reformat with black
```

The code follows PEP 8 (79-column lines, checked with black and flake8),
Google-style docstrings (flake8-docstrings), strict typing (mypy) and pylint.
CI runs the same checks on Python 3.10 to 3.13 for every push and pull request.

## License

[MIT](LICENSE)
