"""
run_scope.py — runner script for the DSA91204A utility library.

Fixes applied vs original
--------------------------
1. Removed non-existent ':MEASure:CLOCk:METHod:JTF:ORDer 2'.
   This command does not exist in the Infiniium 90000-series programmer's
   reference (the JTF bandwidth command implies 2nd-order; there is no
   separate order knob over SCPI).  Sending it polluted the SCPI error queue
   and silently broke the SDA engine state so all CGRade queries returned
   9.9e37 (NO RESULT).
"""

import os
import time
from datetime import datetime
from dsa91204a_utils import DSA91204A, connect

os.makedirs('data', exist_ok=True)

# ── Configuration ──────────────────────────────────────────────────────────
VISA_ADDRESS  = 'TCPIP0::128.141.63.145::5025::SOCKET'
CHANNEL       = 'CHANnel2'   # ← channel 2
SCALE_V       = 0.2
OFFSET_V      = 0.0
DATA_RATE     = 5.12e9
JTF_BW        = 3.072e6
BER           = 1e-12
ACCUM_TIME_S  = 15
N_POINTS      = 1000
EYE_UI_SHOWN = 2.5   # UI to display across the full 10-division window
                     # 2.5 is a good default: eye is clearly visible with
                     # one full period plus some margin on each side.
                     # Increase to 3-4 if you want to see inter-symbol context.
# ──────────────────────────────────────────────────────────────────────────

NO_RESULT = 9.9e37


def safe_q(scope, cmd, timeout_ms=8000):
    old = scope.timeout
    try:
        scope.timeout = timeout_ms
        val = float(scope.query(cmd))
        return None if val >= NO_RESULT else val
    except Exception:
        return None
    finally:
        scope.timeout = old


def main():
    scope_obj = DSA91204A(VISA_ADDRESS)
    ts = datetime.now().strftime('%Y%m%d_%H%M%S')

    # ── Part 1: basic waveform capture ────────────────────────────────────
    scope_obj.initialize(channel=CHANNEL)
    scope_obj.set_channel(channel=CHANNEL, scale_V=SCALE_V,
                          offset_V=OFFSET_V, coupling='DC', impedance='FIFTY')
    
    scope_obj.set_timebase(f':TIMebase:SCALe {EYE_UI_SHOWN / (DATA_RATE * 10):.6e}')
    scope_obj.set_timebase(':TIMebase:REFerence CENTer')

    #scope_obj.set_timebase(channel=CHANNEL, scale_s=1 / DATA_RATE * 2)
    
    scope_obj.single_acquisition(channel=CHANNEL)
    scope_obj.save_image(f'data/screen_{ts}.png', channel=CHANNEL)
    scope_obj.save_waveform_csv(f'data/waveform_{CHANNEL}_{ts}.csv',
                                channel=CHANNEL, n_points=N_POINTS)
    print("\nBasic capture done.")

    # ── Part 2: eye + jitter ──────────────────────────────────────────────
    print("\nSetting up eye diagram...")
    scope = connect(VISA_ADDRESS, timeout_ms=30000)
    try:
        scope.write(f':MEASure:SOURce {CHANNEL}')

        # Infinite persistence + colour grade
        scope.write(':DISPlay:PERSistence INFinite')
        scope.write(':DISPlay:CGRade ON')
        scope.write(':DISPlay:CGRade:SCHeme TEMP')

        # ── Clock recovery — 2nd-order PLL ──────────────────────────────
        # NOTE: ':MEASure:CLOCk:METHod:JTF:ORDer' does NOT exist in the
        # 90000-series programmer's reference (verified against the full
        # command tree).  The JTF bandwidth command implicitly selects 2nd
        # order; no separate order node is required or available.
        scope.write(':MEASure:CLOCk:METHod PLL')
        scope.write(f':MEASure:CLOCk:METHod:JTF {JTF_BW}')
        # ← removed ':MEASure:CLOCk:METHod:JTF:ORDer 2'  (non-existent)
        scope.write(':MEASure:CLOCk:METHod:EDGE BOTH')
        scope.write(':MEASure:CLOCk:VERTical:RANGe 1.0')
        scope.write(':MEASure:CLOCk:VERTical:OFFSet 0.0')

        # RJ/DJ — state ON last, wait for SDA engine
        scope.write(f':MEASure:RJDJ:SOURce {CHANNEL}')
        scope.write(f':MEASure:RJDJ:BER {BER}')
        scope.write(':MEASure:RJDJ:METHod BOTH')
        scope.write(':MEASure:RJDJ:INTerpolate ON')
        scope.write(':MEASure:RJDJ:STATe ON')
        scope.query('*OPC?')
        time.sleep(3)

        # Accumulate
        scope.write(':RUN')
        print(f"Accumulating for {ACCUM_TIME_S}s...")
        time.sleep(ACCUM_TIME_S)
        scope.write(':STOP')
        scope.query('*OPC?')

        # ── Eye measurements ─────────────────────────────────────────────
        scope.write(f':MEASure:SOURce {CHANNEL}')
        print("\n[measure_eye]")
        eye = {}
        for key, cmd in [
            ('eye_height_V',  ':MEASure:CGRade:EHEight?'),
            ('eye_width_s',   ':MEASure:CGRade:EWIDth?'),
            ('jitter_s',      ':MEASure:CGRade:JITTer?'),
            ('crossing_pct',  ':MEASure:CGRade:CROSsing?'),
            ('q_factor',      ':MEASure:CGRade:QFACtor?'),
            ('dc_distortion', ':MEASure:CGRade:DCDistortion?'),
        ]:
            val = safe_q(scope, cmd)
            eye[key] = val
            label = f"{val:.6g}" if val is not None else "NO RESULT (no eye accumulated yet)"
            print(f"  {key:20s} = {label}")

        # ── RJ/DJ ALL breakdown ──────────────────────────────────────────
        print("\n[measure_rjdj]")
        try:
            all_raw = scope.query(':MEASure:RJDJ:ALL?')
            all_vals = []
            for x in all_raw.split(','):
                try:
                    all_vals.append(float(x))
                except ValueError:
                    all_vals.append(9.9e37)

            labels = ['RJ_rms_s', 'RJ_pp_s', 'DJ_pp_s', 'DDJ_pp_s', 'PJ_pp_s', 'TJ_pp_s']
            jitter = {}
            for k, v in zip(labels, all_vals):
                valid = v < NO_RESULT
                jitter[k] = v if valid else None
                label = f"{v:.6g} s ({v * 1e12:.3f} ps)" if valid else "NO RESULT"
                print(f"  {k:15s} = {label}")

            scope_obj.save_results(f'data/results_{ts}', CHANNEL, DATA_RATE, eye, jitter)

        except Exception as e:
            print(f"  RJDJ:ALL? failed: {e}")

        # ── Eye screenshot ───────────────────────────────────────────────
        scope.timeout = 60000
        scope.write(':DISPlay:DATA? PNG')
        img_data = DSA91204A._read_ieee_block(scope)
        with open(f'data/eye_{ts}.png', 'wb') as f:
            f.write(img_data)
        print(f"\n[save_image] {len(img_data):,} bytes → data/eye_{ts}.png")

    finally:
        scope.close()

    print("\nAll done. Files in data/")


if __name__ == '__main__':
    main()
