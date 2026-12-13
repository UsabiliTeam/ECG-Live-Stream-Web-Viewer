"""All constants of the app in one place. Nothing else hardcodes timing, ports or limits."""
from pathlib import Path

# ---- web server ----
HOST = "127.0.0.1"            # localhost only by default: plain HTTP, no login (see README "Security", docs/HANDBUCH.md "Sicherheit")
PORT = 8130
BPM_WS_ORIGINS = ("http://localhost:8000", "http://127.0.0.1:8000")   # web pages of another origin (here: the slide deck served by
                               # Hearts_in_Tune_web tools/serve.py) that may read the heart-rate WebSocket /ws/<who>/bpm. Only that
                               # read-only socket: control and the full data stream stay same-origin. More with --allow-origin.

# ---- storage ----
DATA_DIR = Path(__file__).resolve().parent.parent / "data"          # not in git
NAMES_FILE = DATA_DIR / "names.json"         # per-strap name, colour, address
SETTINGS_FILE = DATA_DIR / "settings.json"   # server-wide settings (settings.py)
COLORS_N = 16                                # strap colours to choose from (web/style.css --c0 ... --c15)

# ---- Polar H10 ----
H10_NAME_PREFIX = "Polar H10"  # advertised name of the straps we list
MAX_STRAPS = 4                 # real straps connected at once (more make the Bluetooth links unstable); simulated ones do not count
ECG_FS = 130                   # Hz, the only ECG rate the H10 offers

# ---- Bluetooth timing ----
SCAN_S = 5.0                   # one scan for nearby straps
SCAN_GRACE_S = 10.0            # a scan may overrun by this much (CoreBluetooth start-up, permission dialog) before it counts as failed
CONNECT_TIMEOUT_S = 8.0        # one connect attempt
RESCAN_S = 4.0                 # fresh discovery of the address after a failed connect (refreshes macOS' stale peripheral cache)
FRESH_ATTEMPTS = 3             # failed connects in a row (each with a fresh discovery) before the normal backoff
MAX_BACKOFF_S = 5.0            # reconnect backoff grows 0.5 s -> this
ACC_FS = 50                    # Hz accelerometer rate (H10: 25/50/100/200); breathing < 1 Hz, movement shows up to 25 Hz
ACC_RANGE_G = 8                # +-g (H10: 2/4/8); samples are milli-g either way, 8 g does not clip during exercise
CTRL_TIMEOUT_S = 4.0           # answer to a PMD control command
STREAM_RETRY_S = 2.0           # a refused ECG or ACC start is requested again this often
NO_DATA_S = 3.0                # connected but no ECG for this long -> state 'noData'
DISCONNECT_TIMEOUT_S = 3.0     # a disconnect on shutdown is abandoned after this
AUTO_SCAN_PAUSE_S = 10.0       # auto-connect (setting): pause between two background scans (each SCAN_S long); keeps the radio
                               # free for the streaming straps most of the time

# ---- respiration from acceleration (resp.py), tuned on a guided breathing course (6-15 / min, breath hold, talking, walking) ----
RESP_DECIMATE = 5              # ACC samples averaged into one respiration sample (50 Hz -> 10 Hz)
RESP_BAND_HZ = (0.08, 0.7)     # breathing band: 5 to 42 breaths / min
RESP_MOTION_HZ = 1.0           # acceleration above this is movement (also the heartbeat, which stays far below the threshold) ...
RESP_MOTION_MG = 15.0          # ... its 1-s RMS above this = movement (at rest 5-8 mg, talking about 26, walking about 135)
RESP_CALM_S = 8.0              # after movement, this long calm before breathing is assessed again (filters settle)
RESP_AXIS_S = 20.0             # breathing direction = principal axis of the band-passed acceleration over this window ...
RESP_LEARN_S = 6.0             # ... first assessed after this long
RESP_HYST_FRAC = 0.3           # a breath turns when the signal moves back this fraction of its range in the last RESP_HYST_WINDOW_S ...
RESP_HYST_WINDOW_S = 10.0
RESP_HYST_MIN_MG = 1.2         # ... but at least this (noise while holding the breath: 0.6-1.0 mg; shallow breathing: 3-6 mg)
RESP_STALE_S = 6.0             # a maximum older than this is a slow drift (e.g. relaxing while holding the breath), not a breath
RESP_MIN_BREATH_S = 1.4        # shortest breath (43 / min)
RESP_RATE_BREATHS = 5          # rate = median of the last intervals between this many breaths (+1)
RESP_NONE_S = 12.0             # no breath for this long, and for RESP_NONE_FACTOR x the usual interval: no breathing movement seen
RESP_NONE_FACTOR = 1.5

# ---- sample bookkeeping of ECG and ACC (hub.SampleTrack) ----
CLOCK_TOL_S = 0.05             # sensor clock may deviate this much from the sample count before it counts as a gap
MAX_GAP_S = 30.0               # a longer gap (or a clock jump backwards) starts a fresh trace instead of a blank stretch

# ---- R-peak detection (rpeak.py) ----
RPEAK_BAND_HZ = 12.0           # centre of the QRS band-pass ...
RPEAK_BAND_Q = 1.0             # ... and its quality factor (about 6-18 Hz)
RPEAK_MWI_S = 0.12             # moving-window integration of the QRS energy
RPEAK_THRESHOLD = 0.3          # a hump above this fraction of the running hump height is a QRS
RPEAK_LEVEL_ADAPT = 0.125      # weight of a new hump in the running height
RPEAK_REFRACTORY_S = 0.25      # no second QRS within this time (caps detection at 240 bpm)
RPEAK_SEARCH_BEFORE_S = 0.15   # the R peak is searched this long before ...
RPEAK_SEARCH_AFTER_S = 0.15    # ... and after the threshold crossing (also the detection delay)
RPEAK_TWAVE_S = 0.36           # a hump this soon after a QRS ...
RPEAK_TWAVE_FRAC = 0.5         # ... and flatter than this x the QRS hump is a T wave
RPEAK_OVERDUE = 1.66           # a beat later than this x mean RR halves the threshold
RPEAK_LOST_S = 2.0             # no QRS for this long: correct the running hump height (rpeak.py, Method step 3)
RPEAK_LEARN_S = 2.0            # learning phase after every (re)start: no detections
RPEAK_SETTLE_S = 0.5           # filter start-up ignored while learning

# ---- RR, artefacts, HRV (hrv.py) ----
RR_MIN_MS, RR_MAX_MS = 300, 2000   # physiological range (200 .. 30 bpm)
RR_ARTEFACT_FRAC = 0.25        # RR further than this from the median of the recent accepted RRs is an artefact
RR_MEDIAN_N = 7                # recent accepted RRs for that median ...
RR_SUCCESSIVE_FRAC = 0.3       # ... unless it is this close to the directly preceding accepted RR (fast real change)
RR_MAX_ARTEFACTS = 5           # this many artefacts in a row: the rhythm really changed, start the median afresh
RMSSD_WINDOW_S = 30.0          # RMSSD over the beats of the last 30 s (ultra-short-term; default of the setting) ...
RMSSD_WINDOW_MIN_S, RMSSD_WINDOW_MAX_S = 10.0, 300.0   # range of the setting
RMSSD_MIN_DIFFS = 10           # ... and only with at least this many successive differences
BPM_BEATS = 5                  # heart rate = mean of the last 5 accepted RRs
BPM_STALE_S = 4.0              # bpm WebSocket: no accepted beat for this long (or the strap stops streaming) -> bpm null
BPM_CHECK_S = 1.0              # ... checked this often

# ---- live clients ----
HISTORY_ACC_S = 60.0           # acceleration replayed to a newly opened view
HISTORY_RESP_S = 300.0         # respiration replayed to a newly opened view
HISTORY_ECG_S = 60.0           # ECG replayed to a newly opened view (fills it at once) ...
HISTORY_BEATS_S = 900.0        # ... and beats (tachogram/RMSSD history up to 15 min)
CLIENT_QUEUE_MAX = 2000        # messages queued for one browser; a client that falls this far behind is disconnected

# ---- simulator (--sim) ----
SIM_BPM = 64.0                 # mean heart rate of the first simulated strap ...
SIM_BPM_STEP = 9.0             # ... each further one beats this much faster, so they are easy to tell apart
SIM_RSA_DEPTH_S = 0.06         # respiratory sinus arrhythmia: RR varies +- this ...
SIM_RESP_HZ = 0.2              # ... at this breathing rate (12 / min)
SIM_FRAME_N = 73               # samples per frame, as the real H10 sends them
SIM_ACC_FRAME_N = 18           # ACC samples per frame (about what the H10 sends at 50 Hz)
SIM_ACC_BREATH_MG = 15.0       # chest wall movement with each breath (milli-g on the axes across the chest) ...
SIM_ACC_NOISE_MG = 2.0         # ... sensor noise
