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

import argparse
import json
import os
import time
from datetime import datetime

DEFAULT_CONFIG = {
    'visa_address': 'TCPIP0::128.141.63.145::5025::SOCKET',
    'channel': 'CHANnel2',
    'data_rate_bps': 5.12e9,
    'eye_ui_shown': 2.5,
    'ber': 1e-12,
    'rjdj_ber': 'E12',
    'accum_time_s': 5,
    'cdr_preset': 'second_order_pll',
    'channel_scale_v': 0.5,
    'channel_offset_v': 0.0,
    'channel_coupling': None,
    'channel_impedance': None,
    'sample_rate_sps': 40e9,
    'cdr_peaking_db': 1.25,
    'rjdj_interpolate': 'LINear',
    'enable_eye_fold': False,
    'enable_jitter_histogram': False,
    'output_dir': 'data',
}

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
NO_RESULT = 9.9e37


# ── Helpers ────────────────────────────────────────────────────────────────

def build_cdr_presets(data_rate_bps):
    return {
        'none': {
            'method': 'NONE', 'bw_mode': None,
            'bw_hz': None, 'edge': None,
            'note': 'No clock recovery — trigger-based folding only',
        },
        'constant_freq': {
            'method': 'CFRequency', 'bw_mode': None,
            'bw_hz': data_rate_bps, 'peaking_db': None, 'edge': 'BOTH',
            'note': 'Constant frequency — ideal fixed-rate clock, no jitter tracking',
        },
        'second_order_pll': {
            'method': 'PLL', 'bw_mode': 'JTF',
            'bw_hz': data_rate_bps / 1667, 'peaking_db': None, 'edge': 'BOTH',
            'note': 'Second-order PLL clock recovery, JTF bandwidth = data_rate/1667',
        },
        'oif_cei': {
            'method': 'PLL', 'bw_mode': 'JTF',
            'bw_hz': data_rate_bps / 1667, 'peaking_db': None, 'edge': 'BOTH',
            'note': 'OIF-CEI 2nd-order PLL, standard compliance bandwidth',
        },
        'tight': {
            'method': 'PLL', 'bw_mode': 'JTF',
            'bw_hz': data_rate_bps / 5000, 'peaking_db': None, 'edge': 'BOTH',
            'note': 'Tighter BW — tracks only slow drift, cleaner eye display',
        },
        'very_tight': {
            'method': 'PLL', 'bw_mode': 'JTF',
            'bw_hz': data_rate_bps / 20000, 'peaking_db': None, 'edge': 'BOTH',
            'note': 'Very tight BW — best looking eye, not for BER extrapolation',
        },
        'ojtf_oif': {
            'method': 'PLL', 'bw_mode': 'OJTF',
            'bw_hz': data_rate_bps / 1667, 'peaking_db': None, 'edge': 'BOTH',
            'note': 'OJTF variant — mathematically equivalent but different numerics',
        },
        'rising_only': {
            'method': 'PLL', 'bw_mode': 'JTF',
            'bw_hz': data_rate_bps / 1667, 'peaking_db': None, 'edge': 'RISing',
            'note': 'Rising edges only — try for asymmetric NRZ',
        },
    }


def load_config(path):
    cfg = DEFAULT_CONFIG.copy()
    if os.path.exists(path):
        with open(path) as f:
            cfg.update(json.load(f))
    return cfg


def parse_args():
    parser = argparse.ArgumentParser(
        description='Run DSA91204A eye and jitter measurements over SCPI.'
    )
    parser.add_argument('--config', default='config.json',
                        help='JSON config path (default: config.json)')
    parser.add_argument('--visa-address')
    parser.add_argument('--channel')
    parser.add_argument('--data-rate-bps', type=float)
    parser.add_argument('--eye-ui-shown', type=float)
    parser.add_argument('--ber', type=float)
    parser.add_argument('--rjdj-ber')
    parser.add_argument('--accum-time-s', type=float)
    parser.add_argument('--cdr-preset',
                        choices=sorted(build_cdr_presets(1.0).keys()))
    parser.add_argument('--output-dir')
    parser.add_argument('--sample-rate-sps', type=float)
    parser.add_argument('--cdr-peaking-db', type=float)
    parser.add_argument('--rjdj-interpolate')
    parser.add_argument('--channel-scale-v', type=float)
    parser.add_argument('--channel-offset-v', type=float)
    parser.add_argument('--channel-coupling')
    parser.add_argument('--channel-impedance')
    parser.add_argument('--enable-eye-fold', action='store_true', default=None,
                        help='Enable the optional MTESt eye folding display.')
    parser.add_argument('--enable-jitter-histogram', action='store_true', default=None,
                        help='Try to switch display to jitter histogram and save a screenshot.')
    return parser.parse_args()


def config_from_args(args):
    cfg = load_config(args.config)
    for key in DEFAULT_CONFIG:
        value = getattr(args, key, None)
        if value is not None:
            cfg[key] = value
    return cfg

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


def valid_measurement_value(value):
    return value is not None and value < NO_RESULT


def _metric_key(name):
    name = name.strip()
    if '(' in name and name.endswith(')'):
        base, fmt = name[:-1].split('(', 1)
        return f"{base}_{fmt}_s".replace('/', '_').replace('-', '_')
    return f"{name}_s".replace('/', '_').replace('-', '_')


def parse_rjdj_all(raw, max_jitter_s):
    parts = [part.strip() for part in raw.split(',') if part.strip()]
    if not parts:
        return {}

    # Older scripts assumed a bare numeric list. Keep that fallback for firmware
    # variants, but the documented format is named triples.
    try:
        nums = [float(part) for part in parts]
    except ValueError:
        nums = None

    if nums is not None:
        labels = ['RJ_rms_s', 'RJ_pp_s', 'DJ_pp_s', 'DDJ_pp_s', 'PJ_pp_s', 'TJ_pp_s']
        return {k: clamp_jitter(v if v < NO_RESULT else None, max_jitter_s)
                for k, v in zip(labels, nums)}

    results = {}
    for i in range(0, len(parts) - 2, 3):
        metric, value, state = parts[i:i + 3]
        try:
            v = float(value)
        except ValueError:
            continue
        key = _metric_key(metric)
        results[key] = clamp_jitter(v if v < NO_RESULT else None, max_jitter_s)
        results[f'{key}_state'] = state
    return results


def read_error(scope):
    """Return one SCPI error queue entry as text."""
    return scope.query(':SYSTem:ERRor?').strip()


def write_checked(scope, cmd, label):
    """Write a command and immediately print any SCPI error it raises."""
    scope.write(cmd)
    err = read_error(scope)
    if not err.startswith('0'):
        print(f"[{label}] {cmd} -> {err}")
        return False
    return True


def clamp_jitter(v, max_jitter_s):
    """Reject physically impossible jitter values below the 9.9e37 sentinel."""
    if v is None:
        return None
    return v if v < max_jitter_s else None


def _setup_clock_recovery(scope, preset: dict):
    method  = preset['method']
    bw_mode = preset['bw_mode']
    bw_hz   = preset['bw_hz']
    peaking = preset['peaking_db']
    edge    = preset['edge']

    print(f"[CDR] {preset['note']}")

    if method == 'CFRequency':
        write_checked(scope, f':MEASure:CLOCk:METHod FIXed,{bw_hz:.6e}', 'CDR')
    elif bw_mode and bw_hz:
        if method == 'PLL' and bw_mode == 'JTF':
            write_checked(
                scope,
                f':MEASure:CLOCk:METHod:JTF SOPLL,{preset["data_rate_bps"]:.6e},'
                f'{bw_hz:.6e},{peaking:.6g}',
                'CDR',
            )
        elif method == 'PLL' and bw_mode == 'OJTF':
            write_checked(
                scope,
                f':MEASure:CLOCk:METHod:OJTF SOPLL,{preset["data_rate_bps"]:.6e},'
                f'{bw_hz:.6e},{peaking:.6g}',
                'CDR',
            )

    if edge and method != 'NONE':
        write_checked(scope, f':MEASure:CLOCk:METHod:EDGE {edge}', 'CDR')

    if method not in ('NONE', 'CFRequency'):
        write_checked(scope, ':MEASure:CLOCk:VERTical:RANGe 1.0', 'CDR')
        write_checked(scope, ':MEASure:CLOCk:VERTical:OFFSet 0.0', 'CDR')

    try:
        print(f"[CDR] method readback: {scope.query(':MEASure:CLOCk:METHod?').strip()}")
    except Exception as e:
        print(f"[CDR] method readback failed: {e}")
    try:
        if bw_mode:
            print(f"[CDR] {bw_mode} readback: "
                  f"{scope.query(f':MEASure:CLOCk:METHod:{bw_mode}?').strip()}")
    except Exception as e:
        print(f"[CDR] {bw_mode} readback failed: {e}")



def dump_errors(scope, label):
    while True:
        err = read_error(scope)
        print(f'[{label}] {err}')
        if err.startswith('0'):
            break

def _save_screenshot(scope, path):
    """Capture and save a PNG screenshot."""
    from dsa91204a_utils import DSA91204A

    scope.timeout = 60000
    scope.write(':DISPlay:DATA? PNG')
    img = DSA91204A._read_ieee_block(scope)
    with open(path, 'wb') as f:
        f.write(img)
    print(f"[screenshot] {len(img):,} bytes → {path}")


# ── Main SCPI measurement ──────────────────────────────────────────────────

def run_scpi(cfg):
    from dsa91204a_utils import DSA91204A, connect

    print("\n" + "=" * 50)
    print("SCPI PATH")
    print("=" * 50)
    ts     = datetime.now().strftime('%Y%m%d_%H%M%S')
    presets = build_cdr_presets(cfg['data_rate_bps'])
    preset = presets[cfg['cdr_preset']]
    preset['data_rate_bps'] = cfg['data_rate_bps']
    preset['peaking_db'] = cfg['cdr_peaking_db']
    max_jitter_s = 2.0 / cfg['data_rate_bps']
    os.makedirs(cfg['output_dir'], exist_ok=True)

    scope = connect(cfg['visa_address'], timeout_ms=30000)
    try:
        # ── Reset ──────────────────────────────────────────────────────────
        scope.write('*RST')
        scope.write('*CLS')
        scope.query('*OPC?')
        scope.write(':AUToscale')
        scope.query('*OPC?')
        dump_errors(scope, 'Reset/autoscale')

        # ── Channel ────────────────────────────────────────────────────────
        write_checked(scope, f":{cfg['channel']}:DISPlay ON", 'Channel setup')
        write_checked(scope, f":{cfg['channel']}:SCALe {cfg['channel_scale_v']}", 'Channel setup')
        write_checked(scope, f":{cfg['channel']}:OFFSet {cfg['channel_offset_v']}", 'Channel setup')
        if cfg.get('channel_coupling'):
            write_checked(scope, f":{cfg['channel']}:COUPling {cfg['channel_coupling']}",
                          'Channel setup')
        if cfg.get('channel_impedance'):
            write_checked(scope, f":{cfg['channel']}:IMPedance {cfg['channel_impedance']}",
                          'Channel setup')
        for ch in ['CHANnel1', 'CHANnel2', 'CHANnel3', 'CHANnel4']:
            if ch != cfg['channel']:
                write_checked(scope, f':{ch}:DISPlay OFF', 'Channel setup')

        # ── Free-run trigger ───────────────────────────────────────────────
        scope.write(':TRIGger:SWEep AUTO')

        dump_errors(scope, 'Free-run trigger')

        # ── Persistence + colour grade ─────────────────────────────────────
        scope.write(':DISPlay:PERSistence INFinite')
        scope.write(':DISPlay:CGRade ON')
        scope.write(':DISPlay:CGRade:SCHeme TEMP')

        dump_errors(scope, 'Persistence + colour grade')

        # ── Timebase — auto-scaled to data rate ────────────────────────────
        scale_s = cfg['eye_ui_shown'] / (cfg['data_rate_bps'] * 10)
        scope.write(f':TIMebase:SCALe {scale_s:.6e}')
        scope.write(':TIMebase:REFerence CENTer')

        dump_errors(scope, 'Timebase — auto-scaled to data rate')

        # ── Optional real-time eye fold (visual display) ───────────────────
        if cfg['enable_eye_fold']:
            scope.write(f":MTESt:SOURce {cfg['channel']}")
            scope.write(':MTESt:FOLDing ON')
            dump_errors(scope, 'Real-time eye fold')

        # ── Sample rate + memory ─────────────────────────────────────────
        scope.write(f":ACQuire:SRATe {cfg['sample_rate_sps']:.6e}")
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
        write_checked(scope, f":MEASure:SOURce {cfg['channel']}", 'Measurement source')
        _setup_clock_recovery(scope, preset)

        # ── Optionally verify actual data rate before committing ───────────
        # Uncomment if you suspect DATA_RATE is slightly wrong:
        measured_rate = safe_q(scope, ':MEASure:DATarate?', timeout_ms=4000)
        if measured_rate:
            print(f"[verify] Measured data rate: {measured_rate/1e9:.6f} Gbps "
                  f"(configured: {cfg['data_rate_bps']/1e9:.6f} Gbps)")

        # ── RJ/DJ — enable last, wait for SDA engine ───────────────────────
        write_checked(scope, f":MEASure:RJDJ:SOURce{cfg['channel']}", 'RJDJ setup')
        write_checked(scope, f":MEASure:RJDJ:BER{cfg['rjdj_ber']}", 'RJDJ setup')
        write_checked(scope, ':MEASure:RJDJ:METHodBOTH', 'RJDJ setup')
        write_checked(scope, f":MEASure:RJDJ:INTerpolate{cfg['rjdj_interpolate']}",
                      'RJDJ setup')
        write_checked(scope, ':MEASure:RJDJ:PLENgthAUTO', 'RJDJ setup')
        write_checked(scope, ':MEASure:RJDJ:STATeON', 'RJDJ setup')
        scope.query('*OPC?')
        dump_errors(scope, 'RJDJ setup')
        time.sleep(3)

        # ── Run and accumulate ─────────────────────────────────────────────
        scope.write(':RUN')
        print(f"Accumulating for {cfg['accum_time_s']}s...")
        time.sleep(cfg['accum_time_s'])
        scope.write(':STOP')
        scope.query('*OPC?')

        # ── Eye measurements ───────────────────────────────────────────────
        scope.write(f":MEASure:SOURce {cfg['channel']}")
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
        eye_png = os.path.join(cfg['output_dir'], f"eye_{cfg['cdr_preset']}_{ts}.png")
        _save_screenshot(scope, eye_png)

        # ── RJ/DJ measurements ─────────────────────────────────────────────
        try:
            rj = clamp_jitter(safe_q(scope, ':MEASure:RJDJ:RJ?', timeout_ms=60000),
                              max_jitter_s)
            tj = clamp_jitter(safe_q(scope, ':MEASure:RJDJ:TJRJDJ?', timeout_ms=60000),
                              max_jitter_s)
            all_raw = scope.query(':MEASure:RJDJ:ALL?')
            jitter  = {'RJ_rms_s': rj, 'TJ_s': tj}
            jitter.update(parse_rjdj_all(all_raw, max_jitter_s))
        except Exception as e:
            print(f"  RJDJ failed: {e}")
            jitter = {}

        print("\n[measure_rjdj]")
        for k, v in jitter.items():
            if k.endswith('_state'):
                print(f"  {k:15s} = {v}")
                continue
            label = f"{v:.6g} s  ({v * 1e12:.3f} ps)" if v is not None else "NO RESULT"
            print(f"  {k:15s} = {label}")

        if cfg['enable_jitter_histogram']:
            try:
                scope.write(':MEASure:JITTer:MEASurement TIEData')
                scope.write(':MEASure:JITTer:HISTogram ON')
                scope.query('*OPC?')
                time.sleep(2)

                jitter_png = os.path.join(
                    cfg['output_dir'], f"jitter_{cfg['cdr_preset']}_{ts}.png")
                _save_screenshot(scope, jitter_png)

                scope.write(':MEASure:JITTer:HISTogram OFF')
            except Exception as e:
                print(f"[jitter histogram] failed (non-fatal): {e}")

        # ── Save results ───────────────────────────────────────────────────
        results_base = os.path.join(cfg['output_dir'], f"results_{cfg['cdr_preset']}_{ts}")
        DSA91204A(cfg['visa_address']).save_results(
            results_base, cfg['channel'], cfg['data_rate_bps'], eye, jitter)

        print(f"\nDone. Files saved with tag: {cfg['cdr_preset']}_{ts}")
        return eye, jitter

    finally:
        scope.close()

if __name__ == '__main__':
    run_scpi(config_from_args(parse_args()))
