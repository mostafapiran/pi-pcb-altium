# Pi PCB for Altium Designer

Design review of the board that is open in Altium Designer. The script lists its findings in the **Messages**
panel, a double click zooms to the place on the board, and a report in the browser explains each one: what was
measured, the limit, the document the limit comes from and what to do, in English or Persian.

[فارسی](README.fa.md) · [Install](#install) · [Use](#use) · [What it checks](#what-it-checks) · [Tested, and not tested](#tested-and-not-tested) ·
[When something goes wrong](#when-something-goes-wrong) · [How it works](#how-it-works) · [Development](#development)

![The report for ODrive v3, a board drawn in Altium Designer](docs/images/report.png)

<sub>The board is [ODrive v3](https://github.com/odriverobotics/ODriveHardware), © 2016 Oskar Weigl, MIT License.</sub>

## Install

1. Download `PiPCB-Altium-….zip` from the [releases page](https://github.com/mostafapiran/pi-pcb-altium/releases) and unpack
   it, for example to `Documents\PiPCB`. It brings its own Python; nothing else is installed.
2. In Altium Designer: **File > Run Script…**, **Browse > From File**, `PiPCB.PrjScr`.

To have it in every session, add it under **Preferences > Scripting System > Global Projects > Install from file**. For a
button or a menu entry: open a board, **View > Toolbars > Customize**, choose **[Scripts]** in the list, and drag
`ReviewBoard` to a toolbar ([Altium's description](https://www.altium.com/documentation/altium-designer/scripting/running-scripts)).

The folder `PiPCB` of this repository works as well, without the bundled Python: the script then uses the Python of KiCad,
or one from python.org or the Microsoft Store (3.9 or later).

## Use

| Script | Does |
|---|---|
| `ReviewBoard` | reviews the board in front, fills the Messages panel, opens the report |
| `ShowFindings` | fills the panel again, for example after *Review again* in the report |
| `OpenReport` | opens the last report |
| `WriteRules` | writes the limits as a `.RUL` file for **Design > Rules**, right-click in the tree, **Import Rules** |

- The review reads the saved file. When the board has unsaved changes the script asks whether to save it.
- Keep the project together: pin names, pin types and part values come from the schematics of the `.PrjPcb` that lists the
  board. Without them the review goes by net names, and the report says so.
- Currents, voltages and your manufacturer are not in the board file. Enter them under **Facts** in the report and press
  *Save beside the board*; they are kept in `pi-pcb.json` for the next time.
- *Review again* in the report reads the board anew: save it in Altium first. The report ends its connection a few
  minutes after you closed the page.

## What it checks

51 checks in eight groups: design rules against the manufacturer's limits (JLCPCB, PCBWay, OSH Park, Eurocircuits or
ECSS-Q-ST-70-12C); circuit faults that show in the netlist (USB-C resistors, I²C pull-ups, crystal capacitors, LEDs, open
supply pins, bus termination); fabrication; currents of tracks and vias by IPC-2152, decoupling, spacing for the voltage by
IPC-2221C, switching loops, thermal vias; impedance from the layer stack, pair skew, return paths, crosstalk; protection,
ground and antennas; assembly and test; routing quality.

The checks and their sources are those of [Pi PCB](https://github.com/mostafapiran/pi-pcb), the engine inside, which
also has a command line for `.PcbDoc` and `.PrjPcb` files and a server for AI agents.

It reads geometry, names and pin types. It does not simulate the circuit, does not read datasheets and does not replace
Altium's design rule check. A passed check is a screening result, not compliance with a standard or permission to build.
Mains insulation needs the product's safety standard and a qualified person.

## Tested, and not tested

- **The script has not been run inside Altium Designer yet.** It is written for Altium Designer 19 and later and uses only
  calls that Altium documents or that published scripts use. The tests compile it with Free Pascal and run it against a
  stand-in for Altium's interface, together with the real program and engine: saving, waiting, messages, double click,
  rules, and what the user is told when something fails. If it stops at your desk, please open an
  [issue](https://github.com/mostafapiran/pi-pcb-altium/issues) with the text of the error and your version of Altium.
- The reader of `.PcbDoc` files was compared with KiCad's importer on 16 public boards of Altium Designer 10 to 24: 6675 of
  6676 pads, all 4520 plated holes and the routed length of every net on every layer are the same.
- The `.RUL` file follows the format of rule files that Altium itself exported; importing it into Altium has not been tried.

## When something goes wrong

| What you see | What helps |
|---|---|
| "Python 3.9 or later was not found" | use the archive of the releases page, or set the environment variable `PI_PCB_PYTHON` to a `python.exe` |
| "is an Altium ASCII file" | **File > Save As…**, type *PCB Binary Files* |
| "There is no review to show yet" after `ShowFindings` | run `ReviewBoard` first; each board needs its own |
| The report cannot be reached any more | its program ended with the page; run `ReviewBoard` again, or `OpenReport` for the last result |
| Anything else | `log.txt` in the folder `PiPCB` under `%APPDATA%\Altium\Altium Designer {…}` holds the details |

## How it works

`PiPCB.pas` writes a request into `PiPCB` under Altium's application data, starts `PiPCB.cmd` and waits for `done.txt`. The
program finds a Python, reads the board file with the engine in `PiPCB/engine`, and answers with `messages.txt`, one
finding per line. The report is served to the browser from this computer (127.0.0.1) with a random key, so that
*Review again* works. Nothing leaves the computer.

## Development

```
python -m unittest discover -s tests             tests; the script itself needs Windows and Free Pascal
python tools/update_engine.py ../pi-pcb          take over a newer engine
python tools/build_package.py                    dist/PiPCB-Altium-<version>.zip
```

`PI_PCB_FPC` names the Free Pascal compiler when it is not on the PATH. The engine is an unchanged copy, listed with its
version and checksums in `PiPCB/engine/ENGINE.json`; faults in checks are mended in
[Pi PCB](https://github.com/mostafapiran/pi-pcb) and then copied here. A push of a tag `v<version>` tests, builds and
publishes the archive.

The script, the program and this text were written with an AI coding assistant (Claude, by Anthropic) and checked with the
tests above.

MIT License. The archive on the releases page also holds the embeddable [Python](https://www.python.org), under its own
licence. Altium and Altium Designer are trademarks of Altium LLC; this project is not connected with Altium.
