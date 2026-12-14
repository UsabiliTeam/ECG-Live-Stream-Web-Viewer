# ECG Live

Live ECG, heart rate variability and breathing from up to four Polar H10 chest straps, shown in the browser. It was built for
lecture-hall demonstrations: every view has a fixed web address that you can embed in your slides, and it fills itself as soon
as the strap behind it starts streaming.

![Two chest straps in one plot: raw ECG with R peaks, tachogram, RMSSD and breathing](docs/screenshots/overlay-two-straps.png)

## What it shows

- **Raw ECG** at 130 Hz, as the strap measures it, with optional **R-peak** markers
- **Tachogram**: each RR interval at the moment of the beat; missed or extra beats show as grey rings and are left out
- **RMSSD** over a sliding window (default 30 s, adjustable)
- **Heart rate**: a large bpm number with a beating heart, e.g. for a corner of a slide
- **Acceleration**: X, Y and Z at 50 Hz
- **Breathing**, read from the acceleration: the chest movement, one dot per breath and the rate per minute. When the chest
  strap cannot tell, the view says why instead of guessing: *movement*, *still detecting* or *no breathing seen*.

Each panel can show one plot per strap or all straps in one plot. All panels share one time axis, so the R peaks of two straps on
the same body line up. The pages come in English and German (chosen by the browser), in light and dark mode.

<p>
  <img src="docs/screenshots/single-strap-acc-breathing.png" alt="One strap: ECG, tachogram, RMSSD, acceleration and breathing" width="49%">
  <img src="docs/screenshots/view-settings.png" alt="The gear menu of a view: panels, R peaks, time windows, theme, language and the address to embed" width="49%">
</p>

## Quick start

You need macOS with Bluetooth, Python 3 and one or more Polar H10 straps. Tested on macOS with Python 3.12.

```sh
sh run.sh            # first run sets up .venv (needs internet once)
sh run.sh --sim 3    # no straps at hand: three simulated straps
```

Then open <http://localhost:8130/>. The first time, macOS asks whether the terminal may use Bluetooth; allow it. On the control
page you can scan for straps, connect them, and give each one a name (e.g. `p1`) and one of 16 colours.

**Connect automatically** (settings on the control page): the server then scans in the background every 15 s and connects every
Polar H10 in range that is not connected yet (at most 4 at a time, `MAX_STRAPS` in `config.py`, so the Bluetooth links stay
stable), e.g. when you hand out straps in a lecture. A strap you disconnect by hand stays
disconnected until you connect it again or switch the setting on again. It connects *any* H10 in range, so switch it on only when
you mean to.

## Fixed addresses

```
/<who>/<panels>?<options>
```

| Part | Values |
|---|---|
| `who` | `all` · a strap's name (`p1`) · a strap's ID (printed on the strap) |
| `panels` | `ecg` `tacho` `rmssd` `bpm` `acc` `resp`, joined with `+` (top to bottom), or `all` (= `ecg+tacho+rmssd` with R peaks) |
| options | `overlay=1` all straps in one plot · `peaks=1` R peaks · `ecg=8`, `tacho=60`, `rmssd=300`, `acc=30`, `resp=60` time windows in s · `layout=columns` · `theme=dark` · `bg=none` transparent · `head=0` · `gear=0` · `lang=de` · `pause=1` pause button (Space; resume jumps to now) |

Examples: `/p1/all`, `/all/ecg+resp?overlay=1`, `/p1/bpm?bg=none&theme=dark`.

**Heart rate for other programs:** the WebSocket `ws://localhost:8130/ws/<who>/bpm` (`who` as above, `all` for every strap) sends
one message per accepted heartbeat, e.g. `{"id": "p1", "bpm": 72}`: `id` is the strap's name (else its ID), `bpm` the same value as
the `bpm` panel. `"bpm": null` means no current value (the strap stopped, was disconnected or had no accepted beat for 4 s). On
opening, each connected strap's current value comes first. On the control page, *Addresses for slides and programs* builds
both addresses: choose a strap (and panels), then *Copy*. You do not need to write these by hand: the gear
at the top left of every view changes the settings live and gives you the address to copy.

## Recording use cases

The recorder saves everything a running server streams to a JSON-lines file: ECG, R peaks, acceleration, breathing and strap
states, all with timestamps. Use it to capture situations such as rest, exercise or a breathing course for later analysis, or to
tune the detectors:

```sh
.venv/bin/python -m ecglive.record --seconds 600            # all straps, all messages, to recordings/<time>.jsonl
.venv/bin/python -m ecglive.record --who p1 --types ecg,beats   # only strap p1, only ECG and beats; stops on Ctrl+C
```

Recordings are health data: `recordings/` is kept out of git. The format is described at the top of
[`ecglive/record.py`](ecglive/record.py).

## How it works

One Python process (asyncio, [bleak](https://github.com/hbldh/bleak) for Bluetooth, [aiohttp](https://docs.aiohttp.org/) for
the web server) connects to the straps. It does all the signal processing once on the server and sends the results to every open
page over a WebSocket. The pages only draw.

- **R peaks:** Pan–Tompkins-style online detector with an adaptive threshold, a T-wave check and automatic polarity
- **RR artefacts:** a beat is rejected if it lies outside 300–2000 ms, or more than 25 % from the recent median (sudden but
  smooth rate changes are allowed)
- **Breathing:** a motion check (acceleration above 1 Hz), a band-pass of 0.08–0.7 Hz, the breathing direction learned as the
  principal axis, then turning points with an adaptive hysteresis

Details, parameters and validation: [docs/HANDBUCH.md](docs/HANDBUCH.md) (German).

## Validation

- **ECG:** two straps worn on the same body for 10 minutes (sitting, standing, walking, exercise) detected the same beats: 100 %,
  98 % during exercise. The median RR difference between the straps was 0.4–2.4 ms.
- **Breathing:** one person followed a paced breathing course for 12 minutes, with timings logged to the millisecond. At rest,
  paced 8, 12 and 15 breaths/min read as 8.0, 12.0 and about 14–17/min. During a 20 s breath hold no false breath was counted.
  Talking, arm movement and walking read as *movement*, as intended. The course is in [`parcours/`](parcours/README.md), so you
  can repeat the test.

Limits:
- The breathing rate follows a change with a delay of about five breaths.
- Very shallow breathing at rest may be missed.
- Breathing has been tested on one person only.

## Development

```sh
sh test.sh    # unit tests, about 10 s, no Bluetooth needed
```

Code layout and module interfaces: see [docs/HANDBUCH.md](docs/HANDBUCH.md#aufbau) and the docstring at the top of each file in
`ecglive/`.

## Security and privacy

- The server listens on `127.0.0.1` only, by default.
- There is no login and no TLS. With `--host 0.0.0.0`, anyone on the network can watch and disconnect straps.
- Requests from other websites are refused (Origin check). One exception: the read-only heart-rate WebSocket may also be read by
  the pages listed in `BPM_WS_ORIGINS` in [`ecglive/config.py`](ecglive/config.py) (default: a slide deck on `localhost:8000`) and
  by any added with `--allow-origin http://localhost:9000`. Control and the full data stream stay same-origin. Scripts without an
  Origin header may read it.
- The server stores and logs no measurements (only the recorder writes them, when you start it). `data/` holds only strap names, colours, addresses and settings, and is not in the repository.

ECG Live is a teaching tool, not a medical device.
