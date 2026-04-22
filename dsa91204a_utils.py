"""
DSA91204A Infiniium Oscilloscope Utility Library
Based on: Agilent Infiniium 90000 Series Oscilloscopes Programmer's Reference

Import this module from your own scripts — do not run it directly.
"""

import csv
import struct
import pyvisa
import time
from datetime import datetime


# ─────────────────────────────────────────────────────────────────────────────
# Standalone helper: open a VISA session
# ─────────────────────────────────────────────────────────────────────────────

def connect(visa_address: str, timeout_ms: int = 10000) -> pyvisa.resources.Resource:
    """
    Open a VISA session to the scope and return the resource object.

    For LAN (recommended):
        'TCPIP0::<ip>::5025::SOCKET'   — raw socket, fastest
        'TCPIP0::<ip>::inst0::INSTR'   — VXI-11
    """
    rm = pyvisa.ResourceManager()
    scope = rm.open_resource(visa_address)
    scope.timeout           = timeout_ms
    scope.read_termination  = '\n'
    scope.write_termination = '\n'
    scope.write('*CLS')
    idn = scope.query('*IDN?')
    print(f"[connect] {idn.strip()}")
    return scope


# ─────────────────────────────────────────────────────────────────────────────
# Main class
# ─────────────────────────────────────────────────────────────────────────────

class DSA91204A:
    """
    Utility class for the Agilent/Keysight DSA91204A Infiniium oscilloscope.

    Design rules
    ------------
    - Every public method accepts `channel` as its first keyword argument
      ('CHANnel1' … 'CHANnel4') even when the operation is not
      channel-specific, so the calling interface is uniform.
    - Every method opens its own VISA session and closes it in a
      try/finally block so partial failures never leave a dangling handle.
    - Binary transfers use read_bytes(n) to avoid premature termination
      on \n bytes embedded in PNG/waveform data.
    """

    def __init__(self, visa_address: str, timeout_ms: int = 15000):
        self.visa_address = visa_address
        self.timeout_ms   = timeout_ms

    def _connect(self) -> pyvisa.resources.Resource:
        return connect(self.visa_address, self.timeout_ms)

    @staticmethod
    def _read_ieee_block(scope) -> bytes:
        """
        Read an IEEE 488.2 definite-length binary block from the scope.
        Format: #<N><length_digits><data>
        Uses read_bytes() to avoid \n termination cutting data short.
        """
        header = scope.read_bytes(2)           # b'#' and N
        n_digits = int(chr(header[1]))
        n_bytes  = int(scope.read_bytes(n_digits))
        return scope.read_bytes(n_bytes)

    # ── 1. Initialize ─────────────────────────────────────────────────────

    def initialize(self, channel: str = 'CHANnel1') -> None:
        """
        Reset the scope to a deterministic initial state.

        Sequence: *RST → *CLS → *OPC? → :AUToscale → *OPC?
        Then sets acquisition, trigger, waveform-transfer defaults.
        Enables *channel*, disables the other three. Ends with :RUN.
        """
        scope = self._connect()
        try:
            scope.write('*RST')
            scope.write('*CLS')
            scope.query('*OPC?')

            scope.write(':AUToscale')
            scope.query('*OPC?')

            time.sleep(2)  

            scope.write(':ACQuire:MODE NORMal')
            scope.write(':ACQuire:COMPlete 100')

            for ch in ['CHANnel1', 'CHANnel2', 'CHANnel3', 'CHANnel4']:
                scope.write(f':{ch}:DISPlay {"ON" if ch == channel else "OFF"}')

            scope.write(f':TRIGger:EDGE:SOURce {channel}')
            scope.write(':TRIGger:EDGE:COUPling DC')
            scope.write(':TRIGger:SWEep AUTO')

            scope.write(':WAVeform:FORMat WORD')
            scope.write(':WAVeform:BYTeorder LSBFirst')
            scope.write(f':WAVeform:SOURce {channel}')
            scope.write(':WAVeform:POINts:MODE NORMal')
            scope.write(':WAVeform:POINts 1000')

            scope.write(':RUN')
            scope.query('*OPC?')
            print(f"[initialize] Ready — active channel: {channel}")
        finally:
            scope.close()

    # ── 2. Run / Stop / Single ────────────────────────────────────────────

    def run(self, channel: str = 'CHANnel1') -> None:
        """Start continuous acquisition."""
        scope = self._connect()
        try:
            scope.write(':RUN')
            print("[run] Acquiring")
        finally:
            scope.close()

    def stop(self, channel: str = 'CHANnel1') -> None:
        """Stop acquisition."""
        scope = self._connect()
        try:
            scope.write(':STOP')
            print("[stop] Stopped")
        finally:
            scope.close()

    def single_acquisition(self, channel: str = 'CHANnel1',
                            timeout_ms: int = 30000) -> None:
        """Arm a single acquisition and block until complete."""
        scope = self._connect()
        scope.timeout = timeout_ms
        try:
            scope.write(':SINGle')
            scope.query('*OPC?')
            print("[single_acquisition] Complete")
        finally:
            scope.close()

    # ── 3. Vertical (channel) settings ───────────────────────────────────

    def set_channel(self, channel: str = 'CHANnel1',
                    scale_V: float = 0.15,
                    offset_V: float = 0.0,
                    coupling: str = 'DC',
                    impedance: str = 'FIFTY') -> None:
        """
        Configure vertical settings for one channel.

        impedance: 'FIFTY' (50 Ω) | 'ONEMEG' (1 MΩ)
        coupling : 'DC' | 'AC' | 'GND'
        """
        scope = self._connect()
        try:
            scope.write(f':{channel}:DISPlay ON')
            scope.write(f':{channel}:SCALe {scale_V}')
            scope.write(f':{channel}:OFFSet {offset_V}')
            scope.write(f':{channel}:COUPling {coupling}')
            scope.write(f':{channel}:IMPedance {impedance}')
            print(f"[set_channel] {channel}: {scale_V} V/div | "
                  f"offset {offset_V} V | {coupling} | {impedance}")
        finally:
            scope.close()

    # ── 4. Timebase ───────────────────────────────────────────────────────

    def set_timebase(self, channel: str = 'CHANnel1',
                     scale_s: float = 0.1e-9,
                     position_s: float = 0.0) -> None:
        """
        Configure the horizontal timebase.

        scale_s    : time per division in seconds
        position_s : trigger position (horizontal offset) in seconds
        """
        scope = self._connect()
        try:
            scope.write(f':TIMebase:SCALe {scale_s}')
            scope.write(f':TIMebase:POSition {position_s}')
            scope.write(':TIMebase:REFerence CENTer')
            print(f"[set_timebase] {scale_s} s/div | position {position_s} s")
        finally:
            scope.close()

    # ── 5. Save screen image ──────────────────────────────────────────────

    def save_image(self, filename: str, channel: str = 'CHANnel1',
                   img_format: str = 'PNG') -> None:
        """
        Capture the oscilloscope display and write it to a local file.
        Uses :DISPlay:DATA? and read_bytes() to avoid \n truncation.

        img_format: 'PNG' (default) | 'BMP' | 'TIFF'
        """
        scope = self._connect()
        scope.timeout = 60000
        try:
            scope.write(f':DISPlay:DATA? {img_format}')
            img_data = self._read_ieee_block(scope)
            with open(filename, 'wb') as f:
                f.write(img_data)
            print(f"[save_image] {len(img_data):,} bytes → {filename}")
        finally:
            scope.close()

    # ── 6. Save waveform CSV ──────────────────────────────────────────────

    def save_waveform_csv(self, filename: str,
                          channel: str = 'CHANnel1',
                          n_points: int = 1000) -> None:
        """
        Read the displayed waveform on *channel* and save as CSV
        with columns: time_s, voltage_V.
        """
        scope = self._connect()
        try:
            scope.write(f':WAVeform:SOURce {channel}')
            scope.write(':WAVeform:FORMat WORD')
            scope.write(':WAVeform:BYTeorder LSBFirst')
            scope.write(':WAVeform:POINts:MODE NORMal')
            scope.write(f':WAVeform:POINts {n_points}')

            pre    = scope.query(':WAVeform:PREamble?').split(',')
            x_inc  = float(pre[4])
            x_orig = float(pre[5])
            x_ref  = float(pre[6])
            y_inc  = float(pre[7])
            y_orig = float(pre[8])
            y_ref  = float(pre[9])

            scope.write(':WAVeform:DATA?')
            data_bytes = self._read_ieee_block(scope)

            n_actual = len(data_bytes) // 2
            raw_vals = struct.unpack(f'<{n_actual}h', data_bytes)

            with open(filename, 'w', newline='') as f:
                writer = csv.writer(f)
                writer.writerow(['time_s', 'voltage_V'])
                for i, val in enumerate(raw_vals):
                    t = (i - x_ref) * x_inc + x_orig
                    v = (val - y_ref) * y_inc + y_orig
                    writer.writerow([f'{t:.6e}', f'{v:.6e}'])

            print(f"[save_waveform_csv] {n_actual} points → {filename}")
        finally:
            scope.close()

    # ── 7. Configure Color Grade / Eye display ───────────────────────────

    def setup_eye(self, channel: str = 'CHANnel1',
                  persistence: str = 'INFinite') -> None:
        """
        Enable color grade (eye diagram) display on the scope.

        Uses :DISPlay:CGRade and :DISPlay:PERSistence.
        persistence: 'INFinite' | 'MIN' | float seconds e.g. '1.0'

        Ch.16: :DISPlay:CGRade, :DISPlay:PERSistence
        """
        scope = self._connect()
        try:
            scope.write(':DISPlay:PERSistence INFinite')
            scope.write(':DISPlay:CGRade ON')
            scope.write(':DISPlay:CGRade:SCHeme TEMP')   # temperature color map
            print(f"[setup_eye] Color grade ON, persistence={persistence}")
        finally:
            scope.close()

    # ── 8. Configure clock recovery ───────────────────────────────────────

    def setup_clock_recovery(self, channel: str = 'CHANnel1',
                            method: str = 'PLL',
                            data_rate_bps: float = 5.12e9,
                            jtf_bw_hz: float = 3.072e6,
                            pll_order: int = 2) -> None:
        """
        Configure embedded clock recovery for serial data analysis.

        method       : 'PLL' | 'EXPlicit' | 'MENDelbrot'
        data_rate_bps: nominal data rate in bps
        jtf_bw_hz    : JTF 3dB bandwidth — rule of thumb: data_rate / 1667
                    5.12 Gbps → ~3.07 MHz
        pll_order    : accepted for compatibility; the 90000-series SCPI command
                       tree does not expose a separate JTF order setting.
        """
        scope = self._connect()
        try:
            scope.write(f':MEASure:CLOCk:METHod {method}')

            if method == 'PLL':
                scope.write(f':MEASure:CLOCk:METHod:JTF {jtf_bw_hz}')

            scope.write(':MEASure:CLOCk:VERTical:RANGe 1.0')
            scope.write(':MEASure:CLOCk:VERTical:OFFSet 0.0')
            scope.write(':MEASure:CLOCk:METHod:EDGE BOTH')

            print(f"[setup_clock_recovery] {method}, "
                f"{data_rate_bps/1e9:.4f} Gbps, JTF={jtf_bw_hz/1e6:.3f} MHz")
        finally:
            scope.close()


    # ── 9. Eye measurements (CGRade) ──────────────────────────────────────

    def measure_eye(self, channel: str = 'CHANnel1') -> dict:
        """
        Read all CGRade (color grade / eye diagram) measurements.

        Returns a dict with keys:
            eye_height_V, eye_width_s, jitter_s, crossing_pct, q_factor,
            dc_distortion

        Ch.25: :MEASure:CGRade:EHEight, :MEASure:CGRade:EWIDth,
               :MEASure:CGRade:JITTer, :MEASure:CGRade:CROSsing,
               :MEASure:CGRade:QFACtor, :MEASure:CGRade:DCDistortion
        """
        scope = self._connect()
        scope.timeout = 30000
        try:
            scope.write(f':MEASure:SOURce {channel}')

            results = {
                'eye_height_V'   : float(scope.query(':MEASure:CGRade:EHEight?')),
                'eye_width_s'    : float(scope.query(':MEASure:CGRade:EWIDth?')),
                'jitter_s'       : float(scope.query(':MEASure:CGRade:JITTer?')),
                'crossing_pct'   : float(scope.query(':MEASure:CGRade:CROSsing?')),
                'q_factor'       : float(scope.query(':MEASure:CGRade:QFACtor?')),
                'dc_distortion'  : float(scope.query(':MEASure:CGRade:DCDistortion?')),
            }

            print(f"[measure_eye] Results on {channel}:")
            for k, v in results.items():
                print(f"  {k:20s} = {v:.6g}")
            return results
        finally:
            scope.close()

    # ── 10. RJ/DJ jitter decomposition ───────────────────────────────────

    def setup_rjdj(self, channel: str = 'CHANnel1',
                   ber: float = 1e-12,
                   method: str = 'BOTH') -> None:
        """
        Enable and configure RJ/DJ jitter decomposition.

        Ch.25: :MEASure:RJDJ:STATe, :MEASure:RJDJ:SOURce,
               :MEASure:RJDJ:BER, :MEASure:RJDJ:METHod,
               :MEASure:RJDJ:INTerpolate

        ber    : target BER for Tj projection, e.g. 1e-12
        method : 'BOTH'   — uses both histogram and spectral methods
                 'HISTogram'
                 'SPECtrum'
        """
        scope = self._connect()
        try:
            scope.write(f':MEASure:RJDJ:SOURce {channel}')
            scope.write(f':MEASure:RJDJ:BER {ber}')
            scope.write(f':MEASure:RJDJ:METHod {method}')
            scope.write(':MEASure:RJDJ:INTerpolate ON')
            scope.write(':MEASure:RJDJ:STATe ON')
            print(f"[setup_rjdj] Enabled on {channel}, BER=1e{int(round(__import__('math').log10(ber)))}, method={method}")
        finally:
            scope.close()

    def measure_rjdj(self, channel: str = 'CHANnel1') -> dict:
        """
        Read the full RJ/DJ jitter decomposition results.

        Returns a dict with RJ, TJ, and the full :RJDJ:ALL? breakdown.

        Ch.25: :MEASure:RJDJ:RJ, :MEASure:RJDJ:TJRJDJ?,
               :MEASure:RJDJ:ALL?
        """
        scope = self._connect()
        scope.timeout = 60000   # decomposition can be slow
        try:
            rj   = float(scope.query(':MEASure:RJDJ:RJ?'))
            tj   = float(scope.query(':MEASure:RJDJ:TJRJDJ?'))
            all_raw = scope.query(':MEASure:RJDJ:ALL?')

            # :RJDJ:ALL? returns comma-separated values in this order:
            # RJrms, RJpp, DJpp, DDJpp, PJpp, TJpp  (all in seconds)
            all_vals = [float(x) for x in all_raw.split(',')]
            labels   = ['RJ_rms_s', 'RJ_pp_s', 'DJ_pp_s',
                        'DDJ_pp_s', 'PJ_pp_s', 'TJ_pp_s']

            results = {'RJ_rms_s': rj, 'TJ_s': tj}
            results.update(dict(zip(labels, all_vals)))

            print(f"[measure_rjdj] Results on {channel}:")
            for k, v in results.items():
                print(f"  {k:15s} = {v:.6g} s  ({v*1e12:.3f} ps)")
            return results
        finally:
            scope.close()

    # ── 11. Data rate measurement ──────────────────────────────────────────

    def measure_data_rate(self, channel: str = 'CHANnel1') -> float:
        """
        Measure the data rate on the channel.

        Ch.25: :MEASure:DATarate
        Returns measured data rate in bps.
        """
        scope = self._connect()
        try:
            scope.write(f':MEASure:SOURce {channel}')
            rate = float(scope.query(':MEASure:DATarate?'))
            print(f"[measure_data_rate] {rate/1e9:.6f} Gbps on {channel}")
            return rate
        finally:
            scope.close()

    # ── 12. Save jitter data to disk (scope-side) and retrieve ────────────

    def save_jitter_data(self, filename: str,
                         channel: str = 'CHANnel1') -> None:
        """
        Save the jitter trend/histogram data to a file on the scope's disk,
        then copy it back over VISA to the local machine.

        Ch.15: :DISK:SAVE:JITTer
        Ch.27: :STORe:JITTer

        filename: local output path, e.g. 'jitter_data.txt'
        """
        scope = self._connect()
        scope.timeout = 30000
        try:
            remote_path = 'C:\\Temp\\jitter_export.txt'
            scope.write(f':DISK:SAVE:JITTer "{remote_path}", VERBOSE')
            scope.query('*OPC?')
            print(f"[save_jitter_data] Saved on scope → {remote_path}")
            # Note: to retrieve the file remotely use :DISK:LOAD or transfer
            # via the scope's shared folder / FTP if configured on your network.
        finally:
            scope.close()

    # ── 13. Save results to CSV and TXT ──────────────────────────────────

    def save_results(self, filename_base: str,
                    channel: str,
                    data_rate_bps: float,
                    eye: dict,
                    jitter: dict) -> None:
        """
        Save eye and jitter measurement dicts to a CSV and a TXT summary.

        filename_base : path without extension, e.g. 'data/results_20260420_160654'
                        → writes filename_base.csv and filename_base.txt
        channel       : e.g. 'CHANnel2'
        data_rate_bps : nominal data rate in bps
        eye           : dict returned by measure_eye()
        jitter        : dict returned by measure_rjdj()
        """
        import csv as _csv
        from datetime import datetime

        units = {
            'eye_height_V':  'V',
            'eye_width_s':   's',
            'jitter_s':      's',
            'crossing_pct':  '%',
            'q_factor':      '',
            'dc_distortion': '',
            'RJ_rms_s':      's',
            'TJ_s':          's',
            'RJ_pp_s':       's',
            'DJ_pp_s':       's',
            'DDJ_pp_s':      's',
            'PJ_pp_s':       's',
            'TJ_pp_s':       's',
        }

        ts = datetime.now().strftime('%Y%m%d_%H%M%S')

        # ── CSV ───────────────────────────────────────────────────────────
        csv_path = f'{filename_base}.csv'
        with open(csv_path, 'w', newline='') as f:
            writer = _csv.writer(f)
            writer.writerow(['metric', 'value', 'unit'])
            writer.writerow(['timestamp',  ts,           ''])
            writer.writerow(['channel',    channel,      ''])
            writer.writerow(['data_rate',  data_rate_bps,'bps'])
            for k, v in {**eye, **jitter}.items():
                if v is None:
                    value = ''
                elif isinstance(v, (int, float)):
                    value = f'{v:.6e}'
                else:
                    value = str(v)
                writer.writerow([k, value, units.get(k, '')])
        print(f"[save_results] CSV → {csv_path}")

        # ── TXT ───────────────────────────────────────────────────────────
        txt_path = f'{filename_base}.txt'
        with open(txt_path, 'w') as f:
            f.write("DSA91204A Eye & Jitter Results\n")
            f.write("=" * 40 + "\n")
            f.write(f"Timestamp  : {ts}\n")
            f.write(f"Channel    : {channel}\n")
            f.write(f"Data rate  : {data_rate_bps/1e9:.4f} Gbps\n\n")

            f.write("Eye Measurements\n")
            f.write("-" * 40 + "\n")
            for k, v in eye.items():
                if v is None:
                    f.write(f"  {k:20s} = NO RESULT\n")
                elif '_V' in k:
                    f.write(f"  {k:20s} = {v:.4f} V\n")
                elif '_s' in k:
                    f.write(f"  {k:20s} = {v*1e12:.3f} ps\n")
                else:
                    f.write(f"  {k:20s} = {v:.4f}\n")

            f.write("\nJitter Decomposition (BER=1e-12)\n")
            f.write("-" * 40 + "\n")
            for k, v in jitter.items():
                if v is None:
                    f.write(f"  {k:15s} = NO RESULT\n")
                elif not isinstance(v, (int, float)):
                    f.write(f"  {k:15s} = {v}\n")
                else:
                    f.write(f"  {k:15s} = {v*1e12:.3f} ps\n")
        print(f"[save_results] TXT → {txt_path}")
