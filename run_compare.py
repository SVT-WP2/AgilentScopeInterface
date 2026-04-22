"""
run_compare.py — DSA91204A SCPI measurement script.

Clock recovery presets
----------------------
Switch CDR_PRESET to try different clock recovery configurations.
See the CDR_PRESETS dict below for all options and their use cases.

If you see traces bleeding into the eye center:
  1. Try progressively tighter JTF bandwidths (presets 'oif_cei' → 'tight' → 'very_tight')
  2. If the eye rotates or drifts horizontally, your DATA_RATE may be slightly off —
     run with verify_data_rate=True to read back the measured rate before folding.
  3. Try 'rising_only' if your signal has asymmetric rise/fall times.
"""

import os
import time
from datetime import datetime
from dsa91204a_utils import DSA91204A, connect

# ── Configuration ──────────────────────────────────────────────────────────
VISA_ADDRESS  = 'TCPIP0::128.141.63.145::5025::SOCKET'
CHANNEL       = 'CHANnel2'
CHANNEL_INT   = 2
DATA_RATE     = 5.12e9           # bps — must match signal exactly for clean eye fold
EYE_UI_SHOWN  = 2.5               # UI across the 10-division horizontal window
BER           = 1e-12
ACCUM_TIME_S  = 5
MAX_JITTER_S  = 2.0 / DATA_RATE   # sanity ceiling: 2 UI

# ── Clock recovery preset selector ────────────────────────────────────────
# Change this string to switch presets.  Options: see CDR_PRESETS below.
CDR_PRESET = 'very_tight'
# ──────────────────────────────────────────────────────────────────────────

# ── Clock recovery presets ─────────────────────────────────────────────────
# Each preset is a dict that get unpacked into _setup_clock_recovery().
# 'method'  : 'PLL' is standard; 'EXTernal' requires a hardware clock input
# 'bw_mode' : 'JTF'  = Jitter Transfer Function 3 dB BW (most common)
#             'OJTF' = Observed JTF — mathematically equivalent but sometimes
#                      behaves differently numerically on this firmware
# 'bw_hz'   : 3 dB bandwidth of the CDR PLL loop filter
#             Rule of thumb for NRZ:
#               OIF-CEI 2nd order: DATA_RATE / 1667  (~6 MHz @ 10G)
#               Tight:             DATA_RATE / 5000  (~2 MHz @ 10G)
#               Very tight:        DATA_RATE / 20000 (~500 kHz @ 10G)
#             Wider BW → clock tracks more jitter → cleaner BER-extrapolated
#             numbers but noisier-looking eye center.
#             Narrower BW → clock ignores fast jitter → cleaner eye display
#             but jitter decomposition may overcount DJ.
# 'edge'    : 'BOTH'    = use all transitions (balanced NRZ)
#             'RISing'  = rising edges only (try if rise/fall asymmetric)
#             'FALLing' = falling edges only
CDR_PRESETS = {
    
    # No clock recovery — scope uses trigger as fold reference
    'none': {
        'method': 'NONE', 'bw_mode': None,
        'bw_hz': None, 'edge': None,
        'note': 'No clock recovery — trigger-based folding only',
    },
    # Constant frequency — ideal clock at exactly DATA_RATE, no PLL tracking
    'constant_freq': {
        'method': 'CFRequency', 'bw_mode': None,
        'bw_hz': None, 'edge': 'BOTH',
        'note': 'Constant frequency — ideal fixed-rate clock, no jitter tracking',
    },

    # OIF-CEI compliant — correct for standards-based measurements
    'oif_cei': {
        'method': 'PLL', 'bw_mode': 'JTF',
        'bw_hz': DATA_RATE / 1667, 'edge': 'BOTH',
        'note': 'OIF-CEI 2nd-order PLL, standard compliance bandwidth',
    },
    # Tighter loop — better visual eye, still reasonable for most signals
    'tight': {
        'method': 'PLL', 'bw_mode': 'JTF',
        'bw_hz': DATA_RATE / 5000, 'edge': 'BOTH',
        'note': 'Tighter BW — tracks only slow drift, cleaner eye display',
    },
    # Very tight — best visual eye, use for display/debug only
    'very_tight': {
        'method': 'PLL', 'bw_mode': 'JTF',
        'bw_hz': DATA_RATE / 20000, 'edge': 'BOTH',
        'note': 'Very tight BW — best looking eye, not for BER extrapolation',
    },
    # OJTF variant of OIF-CEI — try if JTF gives numerical issues
    'ojtf_oif': {
        'method': 'PLL', 'bw_mode': 'OJTF',
        'bw_hz': DATA_RATE / 1667, 'edge': 'BOTH',
        'note': 'OJTF variant — mathematically equivalent but different numerics',
    },
    # Rising edges only — try for asymmetric rise/fall signals
    'rising_only': {
        'method': 'PLL', 'bw_mode': 'JTF',
        'bw_hz': DATA_RATE / 1667, 'edge': 'RISing',
        'note': 'Rising edges only — try for asymmetric NRZ',
    },
}

NO_RESULT = 9.9e37


# ── Helpers ────────────────────────────────────────────────────────────────

def safe_q(scope, cmd, timeout_ms=8000):
    """Query a float; return None on 9.9e37 sentinel or any exception."""
    old = scope.timeout
    try:
        scope.timeout = timeout_ms
        val = float(scope.query(cmd))
        return None if val >= NO_RESULT else val
    except Exception:
        return None
    finally:
        scope.timeout = old


def clamp_jitter(v):
    """Reject physically impossible jitter values below the 9.9e37 sentinel."""
    if v is None:
        return None
    return v if v < MAX_JITTER_S else None


def _setup_clock_recovery(scope, preset: dict):
    method  = preset['method']
    bw_mode = preset['bw_mode']
    bw_hz   = preset['bw_hz']
    edge    = preset['edge']

    print(f"[CDR] {preset['note']}")
    scope.write(f':MEASure:CLOCk:METHod {method}')

    if method == 'CFRequency':
        scope.write(f':MEASure:CLOCk:METHod:CFRequency')
    elif bw_mode and bw_hz:
        scope.write(f':MEASure:CLOCk:METHod:{bw_mode} {bw_hz:.6e}')

    if edge and method != 'NONE':
        scope.write(f':MEASure:CLOCk:METHod:EDGE {edge}')

    if method not in ('NONE', 'CFRequency'):
        scope.write(':MEASure:CLOCk:VERTical:RANGe 1.0')
        scope.write(':MEASure:CLOCk:VERTical:OFFSet 0.0')



def dump_errors(scope, label):
    while True:
        err = scope.query(':SYSTem:ERRor?').strip()
        print(f'[{label}] {err}')
        if err.startswith('0'):
            break

def _save_screenshot(scope, path):
    """Capture and save a PNG screenshot."""
    scope.timeout = 60000
    scope.write(':DISPlay:DATA? PNG')
    img = DSA91204A._read_ieee_block(scope)
    with open(path, 'wb') as f:
        f.write(img)
    print(f"[screenshot] {len(img):,} bytes → {path}")


# ── Main SCPI measurement ──────────────────────────────────────────────────

def run_scpi():
    print("\n" + "=" * 50)
    print("SCPI PATH")
    print("=" * 50)
    ts     = datetime.now().strftime('%Y%m%d_%H%M%S')
    preset = CDR_PRESETS[CDR_PRESET]
    os.makedirs('data', exist_ok=True)

    scope = connect(VISA_ADDRESS, timeout_ms=30000)
    try:
        # ── Reset ──────────────────────────────────────────────────────────
        scope.write('*RST')
        scope.write('*CLS')
        scope.query('*OPC?')
        scope.write(':AUToscale')
        scope.query('*OPC?')

        # ── Channel ────────────────────────────────────────────────────────
        scope.write(f':{CHANNEL}:DISPlay ON')
        scope.write(f':{CHANNEL}:SCALe 0.5')
        scope.write(f':{CHANNEL}:OFFSet 0.0')
        scope.write(f':{CHANNEL}:COUPling DC')
        scope.write(f':{CHANNEL}:IMPedance FIFTY')
        for ch in ['CHANnel1', 'CHANnel2', 'CHANnel3', 'CHANnel4']:
            if ch != CHANNEL:
                scope.write(f':{ch}:DISPlay OFF')

        err = scope.query(':SYSTem:ERRor?')
        print(f"[error check] {err}")

        # ── Free-run trigger ───────────────────────────────────────────────
        scope.write(':TRIGger:SWEep AUTO')

        dump_errors(scope, 'Free-run trigger')

        # ── Persistence + colour grade ─────────────────────────────────────
        scope.write(':DISPlay:PERSistence INFinite')
        scope.write(':DISPlay:CGRade ON')
        scope.write(':DISPlay:CGRade:SCHeme TEMP')

        dump_errors(scope, 'Persistence + colour grade')

        # ── Timebase — auto-scaled to data rate ────────────────────────────
        scale_s = EYE_UI_SHOWN / (DATA_RATE * 10)
        scope.write(f':TIMebase:SCALe {scale_s:.6e}')
        scope.write(':TIMebase:REFerence CENTer')

        dump_errors(scope, 'Timebase — auto-scaled to data rate')

        # ── Real-time eye fold (visual display) ───────────────────────────
        scope.write(f':MTESt:SOURce {CHANNEL}')
        scope.write(':MTESt:FOLDing ON')

        dump_errors(scope, 'Real-time eye fold')

        # ── Sample rate + memory ─────────────────────────────────────────
        scope.write(':ACQuire:SRATe 40E9')          # 40 GSa/s, matches your manual setup
        scope.write(':ACQuire:POINts:AUTO ON')      # default memory

        dump_errors(scope, 'Sample rate + memory')

        # ── Switching threshold — 50% Vp-p ──────────────────────────────
        #scope.write(f':MEASure:SOURce {CHANNEL}')
        #scope.write(':MEASure:THResholds:METHod PERCent')
        #scope.write(':MEASure:THResholds:PERCent 50')

        #dump_errors(scope, 'Switching threshold')

        # ── TIE with time ────────────────────────────────────────────────
        #scope.write(f':MEASure:TIEData {CHANNEL}')

        #dump_errors(scope, 'TIE with time')

        # ── Clock recovery ─────────────────────────────────────────────────
        _setup_clock_recovery(scope, preset)

        # ── Optionally verify actual data rate before committing ───────────
        # Uncomment if you suspect DATA_RATE is slightly wrong:
        measured_rate = safe_q(scope, ':MEASure:DATarate?', timeout_ms=4000)
        if measured_rate:
            print(f"[verify] Measured data rate: {measured_rate/1e9:.6f} Gbps "
                  f"(configured: {DATA_RATE/1e9:.6f} Gbps)")

        # ── RJ/DJ — enable last, wait for SDA engine ───────────────────────
        scope.write(f':MEASure:RJDJ:SOURce {CHANNEL}')
        scope.write(f':MEASure:RJDJ:BER {BER}')
        scope.write(':MEASure:RJDJ:METHod BOTH')
        scope.write(':MEASure:RJDJ:INTerpolate ON')
        scope.write(':MEASure:RJDJ:STATe ON')
        scope.query('*OPC?')
        time.sleep(3)

        # ── Run and accumulate ─────────────────────────────────────────────
        scope.write(':RUN')
        print(f"Accumulating for {ACCUM_TIME_S}s...")
        time.sleep(ACCUM_TIME_S)
        scope.write(':STOP')
        scope.query('*OPC?')

        # ── Eye measurements ───────────────────────────────────────────────
        scope.write(f':MEASure:SOURce {CHANNEL}')
        eye = {
            'eye_height_V':  safe_q(scope, ':MEASure:CGRade:EHEight?'),
            'eye_width_s':   safe_q(scope, ':MEASure:CGRade:EWIDth?'),
            'jitter_s':      safe_q(scope, ':MEASure:CGRade:JITTer?'),
            'crossing_pct':  safe_q(scope, ':MEASure:CGRade:CROSsing?'),
            'q_factor':      safe_q(scope, ':MEASure:CGRade:QFACtor?'),
            'dc_distortion': safe_q(scope, ':MEASure:CGRade:DCDistortion?'),
        }
        print("\n[measure_eye]")
        for k, v in eye.items():
            label = f"{v:.6g}" if v is not None else "NO RESULT"
            print(f"  {k:20s} = {label}")

        # ── Screenshot 1: eye diagram ──────────────────────────────────────
        eye_png = f'data/eye_{CDR_PRESET}_{ts}.png'
        _save_screenshot(scope, eye_png)

        # ── RJ/DJ measurements ─────────────────────────────────────────────
        try:
            rj = clamp_jitter(safe_q(scope, ':MEASure:RJDJ:RJ?',     timeout_ms=60000))
            tj = clamp_jitter(safe_q(scope, ':MEASure:RJDJ:TJRJDJ?', timeout_ms=60000))
            all_raw = scope.query(':MEASure:RJDJ:ALL?')
            all_vals = []
            for x in all_raw.split(','):
                try:
                    all_vals.append(float(x))
                except ValueError:
                    all_vals.append(9.9e37)
            labels  = ['RJ_rms_s', 'RJ_pp_s', 'DJ_pp_s', 'DDJ_pp_s', 'PJ_pp_s', 'TJ_pp_s']
            jitter  = {'RJ_rms_s': rj, 'TJ_s': tj}
            jitter.update({k: clamp_jitter(v if v < NO_RESULT else None)
                           for k, v in zip(labels, all_vals)})
        except Exception as e:
            print(f"  RJDJ failed: {e}")
            jitter = {}

        print("\n[measure_rjdj]")
        for k, v in jitter.items():
            label = f"{v:.6g} s  ({v * 1e12:.3f} ps)" if v is not None else "NO RESULT"
            print(f"  {k:15s} = {label}")

        # ── Jitter histogram display + screenshot ──────────────────────────
        # Switch the scope display to the jitter histogram view, wait for
        # it to render, capture a screenshot, then return to the eye view.
        try:
            scope.write(f':MEASure:JITTer:MEASurement TIEData')  # TIE = Time Interval Error
            scope.write(':MEASure:JITTer:HISTogram ON')
            scope.query('*OPC?')
            time.sleep(2)   # give the histogram time to render

            jitter_png = f'data/jitter_{CDR_PRESET}_{ts}.png'
            _save_screenshot(scope, jitter_png)

            # Save jitter data to CSV on the scope's local disk (optional)
            # scope.write(f':DISK:SAVE:JITTer "C:\\jitter_{ts}.txt"')

            # Restore eye display
            scope.write(':MEASure:JITTer:HISTogram OFF')
        except Exception as e:
            print(f"[jitter histogram] failed (non-fatal): {e}")
            jitter_png = None

        # ── Save results ───────────────────────────────────────────────────
        DSA91204A(VISA_ADDRESS).save_results(
            f'data/results_{CDR_PRESET}_{ts}', CHANNEL, DATA_RATE, eye, jitter)

        print(f"\nDone. Files saved with tag: {CDR_PRESET}_{ts}")
        return eye, jitter

    finally:
        scope.close()


# ── RPI path (currently blocked on Win11 — see module docstring) ───────────

def run_rpi():
    print("\n" + "=" * 50)
    print("RPI PATH (Windows only)")
    print("=" * 50)
    from dsa91204A_rpi import DSA91204A_RPI
    ts = datetime.now().strftime('%Y%m%d_%H%M%S')
    os.makedirs('data', exist_ok=True)

    preset = CDR_PRESETS[CDR_PRESET]
    scope  = DSA91204A_RPI(VISA_ADDRESS.replace('5025::SOCKET', 'inst0::INSTR'))
    scope.connect()
    try:
        scope.setup_sda(
            channel=CHANNEL_INT,
            data_rate_bps=DATA_RATE,
            clock_method=preset['method'],
            jtf_bw_hz=preset['bw_hz'],
            pll_order=2,
            ber=BER,
        )
        scope.run()
        print(f"Accumulating for {ACCUM_TIME_S}s...")
        time.sleep(ACCUM_TIME_S)
        scope.stop()

        eye    = scope.measure_eye()
        jitter = scope.measure_rjdj()
        scope.save_image(f'data/rpi_eye_{ts}.png')
        return eye, jitter
    finally:
        scope.disconnect()


def compare(scpi_eye, scpi_jitter, rpi_eye, rpi_jitter):
    print("\n" + "=" * 50)
    print("COMPARISON")
    print("=" * 50)
    print(f"{'Metric':<22} {'SCPI':>15} {'RPI':>15} {'Delta':>15}")
    print("-" * 67)
    for k in scpi_eye:
        if k in rpi_eye:
            a, b = scpi_eye[k], rpi_eye[k]
            if a is None or b is None:
                print(f"{k:<22} {'NO RESULT':>15} {'NO RESULT':>15} {'N/A':>15}")
            else:
                print(f"{k:<22} {a:>15.6g} {b:>15.6g} {abs(a - b):>15.6g}")
    for k in scpi_jitter:
        if k in rpi_jitter:
            a, b = scpi_jitter[k], rpi_jitter[k]
            if a is None or b is None:
                print(f"{k:<22} {'NO RESULT':>15} {'NO RESULT':>15} {'N/A':>15}")
            else:
                print(f"{k:<22} {a * 1e12:>14.3f}ps {b * 1e12:>14.3f}ps "
                      f"{abs(a - b) * 1e12:>14.3f}ps")


if __name__ == '__main__':
    scpi_eye, scpi_jitter = run_scpi()

    # if platform.system() == 'Windows':
    #     rpi_eye, rpi_jitter = run_rpi()
    #     compare(scpi_eye, scpi_jitter, rpi_eye, rpi_jitter)
