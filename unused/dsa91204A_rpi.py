# dsa91204a_rpi.py
# Windows only — requires: pip install pywin32
# The RPI COM server must be enabled on the scope (it is by default on DSA models)

import win32com.client

class DSA91204A_RPI:
    """
    Controls the DSA91204A via the Keysight Infiniium RPI (Remote Programming
    Interface) — a COM automation server running on the scope's Windows OS.
    This drives the same GUI application as the Serial Data Wizard.

    Requirements
    ------------
    - Windows PC only (COM automation)
    - pip install pywin32
    - The scope's RPI server must be reachable:
      typically via DCOM over the network, or via the VISA address

    Usage
    -----
    scope = DSA91204A_RPI("TCPIP0::128.141.63.145::inst0::INSTR")
    scope.connect()
    scope.setup_sda(channel=1, data_rate_bps=1.25e9)
    results = scope.measure_eye()
    scope.disconnect()
    """

    def __init__(self, visa_address: str):
        self.visa_address = visa_address
        self.app = None

    def connect(self):
        """Connect to the Infiniium RPI COM server."""
        self.app = win32com.client.Dispatch("AgilentInfiniium.Application")
        self.app.Connect(self.visa_address)
        print(f"[RPI connect] {self.app.Identification}")

    def disconnect(self):
        if self.app:
            self.app.Disconnect()
            self.app = None
            print("[RPI disconnect] Done")

    def setup_sda(self, channel: int = 1,
                data_rate_bps: float = 5.12e9,
                clock_method: str = "PLL",
                jtf_bw_hz: float = 3.072e6,
                pll_order: int = 2,
                ber: float = 1e-12) -> None:
        sda = self.app.SerialDataAnalysis
        sda.Source = f"Channel{channel}"
        sda.DataRate = data_rate_bps
        sda.ClockRecoveryMethod = clock_method
        if clock_method == "PLL":
            sda.ClockRecoveryJTFBandwidth = jtf_bw_hz
            sda.ClockRecoveryPLLOrder = pll_order   # 2nd order
        sda.TargetBER = ber
        sda.Apply()
        print(f"[RPI setup_sda] CH{channel}, {data_rate_bps/1e9:.4f} Gbps, "
            f"{clock_method} order={pll_order}, JTF={jtf_bw_hz/1e6:.3f} MHz")


    def run(self):
        self.app.Run()
        print("[RPI run] Acquiring")

    def stop(self):
        self.app.Stop()
        print("[RPI stop] Stopped")

    def measure_eye(self) -> dict:
        """Read eye measurements via RPI."""
        meas = self.app.Measurements
        results = {
            'eye_height_V' : meas.EyeHeight,
            'eye_width_s'  : meas.EyeWidth,
            'jitter_s'     : meas.Jitter,
            'crossing_pct' : meas.CrossingPercent,
            'q_factor'     : meas.QFactor,
        }
        print("[RPI measure_eye]")
        for k, v in results.items():
            print(f"  {k:20s} = {v:.6g}")
        return results

    def measure_rjdj(self) -> dict:
        """Read RJ/DJ decomposition via RPI."""
        jit = self.app.JitterAnalysis
        results = {
            'RJ_rms_s' : jit.RandomJitter,
            'DJ_pp_s'  : jit.DeterministicJitter,
            'TJ_pp_s'  : jit.TotalJitter,
            'DDJ_pp_s' : jit.DataDependentJitter,
            'PJ_pp_s'  : jit.PeriodicJitter,
        }
        print("[RPI measure_rjdj]")
        for k, v in results.items():
            print(f"  {k:15s} = {v:.6g} s  ({v*1e12:.3f} ps)")
        return results

    def save_image(self, filename: str) -> None:
        """Save screen capture via RPI."""
        self.app.SaveScreen(filename)
        print(f"[RPI save_image] → {filename}")
