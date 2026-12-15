"""Parameterized benchmark netlists. All W and L values are in micrometres."""

import math
import re
from spice import GYM

SRC = GYM / "AnalogGym"
AMPS = """Alfio_RAFFC Fan_SMC HoiLee_AFFC Leung_DFCFC1 Leung_DFCFC2 Leung_NMCF
Leung_NMCNR Peng_ACBC Peng_IAC Peng_TCFC Qu2017_AZC Ramos_PFC Sau_CFCC Song_DACFC Yan_AZ""".split()
SYSTEMS = ["LDO", "PLL", "ADC", "DAC", "PGA"]
REFERENCES = {
    "ADC": "https://www.analog.com/media/en/training-seminars/tutorials/MT-020.pdf#page=5",
    "DAC": "https://www.analog.com/media/en/training-seminars/tutorials/MT-015.pdf#page=4",
    "PGA": "https://www.analog.com/media/en/training-seminars/design-handbooks/system-applications-guide/Section3.pdf#page=5",
}
LDO = SRC / "Low Dropout Regulator/design_variables/ldo_simple.txt"


def sources(name):
    if name in AMPS:
        return [
            SRC / "Amplifier" / folder / (name + "_Pin_3")
            for folder in ("spice_netlist", "design_variables")
        ]
    if name == "LDO":
        return [LDO]
    if name == "PLL":
        return [SRC / "Phase-Locked Loop/config.py"]
    return []


def values(data):
    rows = [
        list(map(float, line.split())) for line in data.splitlines() if line.strip()
    ]
    if not rows or not all(math.isfinite(x) for r in rows for x in r):
        raise ValueError("empty/nonfinite simulator output")
    return rows


def scale(x):
    unit = {"f": 1e-15, "p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 0.001, "k": 1000}
    return float(x[:-1]) * unit[x[-1]] if x[-1] in unit else float(x)


def models(text, cfg):
    for kind, symbol in (("pmos", "p"), ("nmos", "n")):
        text = text.replace(
            f"sky130_fd_pr__{symbol}fet_01v8", cfg.class_to_subckt[kind]
        )
    return text


def parallel(body, pdk):
    """GF180 3p3 wrappers do not pass m to m0. Preserve each unit's W/L."""
    if pdk != "gf180mcu":
        return body
    params = dict(re.findall(r"\b(\w+)=([\d.]+)\b", body.lower()))

    def expand(match):
        name, rest, expr = match.groups()
        factors = expr.lower().strip("'").split("*")
        count = math.prod(int(params.get(s, s)) for s in factors)
        if not 1 <= count <= 5000:
            raise ValueError(expr)
        return "\n".join(f"{name}_u{k}{rest}" for k in range(count))

    return re.sub(
        r"(?im)^(x\w+)( [^\n]*[np]mos_3p3 [^\n]*?) m=(\S+)[ \t]*$", expand, body
    )


def control(lines):
    return (
        ".control\nset wr_singlescale\nset numdgt=12\n"
        + lines
        + "\nquit\n.endc\n.end\n"
    )


def amplifier(name, cfg, point, scenario):
    net, var = sources(name)
    params = dict(re.findall(r"(\w+)=([\w.]+)", var.read_text().lower()))

    def field(key):
        return next(k for k in params if k.endswith("_" + key + "_gm1_pmos"))

    bias = next(k for k in params if k.startswith("current_"))
    mult = float(params[field("m")])
    i0 = scale(params[bias])
    # Reference branch current as the first per-input estimate, not measured input Id.
    width = round(max(0.5, min(30, i0 / mult / point["Id_W_A_per_um"])), 3)
    params[field("w")] = str(width)
    target = (10, 20, 40)[scenario] * i0 * cfg.vdd_nom
    load = scale(params["cload"]) * (0.6, 1, 1.5)[scenario]

    def deck(current):
        assignments = dict(params, **{bias: f"{current:.12g}"})
        text = "".join(f".param {k}={v}\n" for k, v in assignments.items())
        text += models(net.read_text(), cfg) + "\n"
        # DC unity feedback, opened for AC by a buffered, very slow low-pass.
        return (
            text
            + f"""Xamp 0 vdd fb in out {name}_Pin_3
Vin in 0 {params['vcm']} AC 1
Ebuf sense 0 out 0 1
Rlp sense fb 1e9
Clp fb 0 1
Cload_out out 0 {load:.10g}
"""
            + control(
                "op\nwrdata op.dat v(out) i(vdd)\nac dec 8 10 1e9\nwrdata ac.dat vdb(out)"
            )
        )

    def read(raw):
        _, out, i = values(raw["op.dat"])[0]
        ac = values(raw["ac.dat"])
        if len(ac) != 65 or i >= 0:
            raise ValueError("invalid AC or supply current")
        return dict(
            power_W=-i * cfg.vdd_nom,
            output_V=out,
            gain_10Hz_dB=ac[0][1],
            gain_100kHz_dB=ac[32][1],
            gain_10MHz_dB=ac[48][1],
            follower_offset_V=out - scale(params["vcm"]),
        )

    return dict(
        knob="reference_A",
        initial=i0,
        target=target,
        metric="power_W",
        direction=1,
        files=["op.dat", "ac.dat"],
        deck=deck,
        read=read,
        sizing=dict(
            role="gm1 PMOS input pair",
            W_um=width,
            M=mult,
            estimate_A=i0,
            load_F=load,
            common_mode_V=scale(params["vcm"]),
        ),
        rationale="Set the matched PMOS input width from the reference current divided by M and LUT current density. Adjust mirror bias to track supply power. Check gain and follower offset for loss of headroom.",
    )


def lookup_request(name, scenario):
    kind, length = "nmos", 1.0
    if name in AMPS:
        text = sources(name)[1].read_text().lower()
        kind, length = "pmos", float(re.search(r"_l_gm1_pmos=([\d.]+)", text)[1])
    if name in ("LDO", "PLL", "DAC", "PGA"):
        length = 0.5
    return kind, length, (16, 13, 10)[scenario]


def system(name, cfg, point, scenario):
    v = cfg.vdd_nom
    n, p = [cfg.class_to_subckt[k] for k in ("nmos", "pmos")]
    i = (5, 9, 15)[scenario] * 1e-6
    w = round(max(0.5, min(24, i / point["Id_W_A_per_um"])), 3)
    sizing = dict(W_um=w, estimate_A=i)

    def task(role, knob, x, metric, goal, sign, why):
        sizing.update(role=role)
        return dict(
            knob=knob,
            initial=x,
            metric=metric,
            target=goal,
            direction=sign,
            sizing=sizing,
            rationale=why,
            files=["trace.dat"],
            deck=deck,
            read=read,
        )

    if name == "LDO":
        # Preserve all six MOS connections. Use ideal, explicit compensation components.
        mos = "\n".join(
            line for line in LDO.read_text().splitlines() if line.startswith("XM")
        )
        mos = models(mos, cfg)
        ref = 0.56 * v
        load = (1, 3, 6)[scenario] * 1e-3
        sizing.update(load_A=load, reference_V=ref)

        def deck(r):
            return f""".subckt ldo Vdd vinp vinn Vb Vss Vreg
.param L_M1=2 L_M2=2 L_M3=.5 L_M4=.5 L_M5=.5 L_M6=.5
.param W_M1=8 W_M2=8 W_M3=20 W_M4=20 W_M5={w} W_M6=20
.param M_M1=1 M_M2=1 M_M3=1 M_M4=1 M_M5=4 M_M6=100
{mos}
Rz net22 vout1 5k
Cfb net22 Vreg 5p
.ends
Xreg vdd fb ref bias 0 out ldo
Vbias bias 0 {point['VGS_abs_V']}
Vref ref 0 {ref}
Rtop out fb {r}
Rbot fb 0 100k
Cl out 0 100p
Iload out 0 {load}
""" + control(
                f"dc Iload {load/10} {load} {load/10}\nwrdata trace.dat v(out) i(vdd)"
            )

        def read(raw):
            rows = values(raw["trace.dat"])
            if len(rows) != 10:
                raise ValueError("short LDO sweep")
            return dict(
                output_V=rows[-1][1],
                light_load_V=rows[0][1],
                load_regulation_V_per_A=(rows[0][1] - rows[-1][1]) / (0.9 * load),
                supply_A=-rows[-1][2],
            )

        return task(
            "error amplifier tail",
            "Rtop_ohm",
            25000,
            "output_V",
            0.8 * v,
            1,
            "Use the LUT gate bias on the tail. The PMOS pass stage inverts, so return the divided output to vinp. Raise Rtop to increase the regulated voltage and check load droop.",
        )

    if name == "ADC":
        low, high = 0.62 * v, 0.88 * v
        sizing.update(input_min_V=low, input_max_V=high)

        def deck(current):
            lines = [f"Vlow t0 0 {low}", f"Vhigh t8 0 {high}", "Vin in 0 0"]
            for j in range(1, 9):
                lines.append(f"R{j} t{j-1} t{j} 10k")
                if j < 8:
                    lines.extend(
                        [
                            f"Xl{j} l{j} in s{j} 0 {n} w={w} l=1",
                            f"Xr{j} r{j} t{j} s{j} 0 {n} w={w} l=1",
                            f"It{j} s{j} 0 {current}",
                            f"Rl{j} vdd l{j} 18k",
                            f"Rr{j} vdd r{j} 18k",
                        ]
                    )
            expr = " ".join(f"v(r{j},l{j})" for j in range(1, 8))
            return (
                "\n".join(lines)
                + "\n"
                + control(
                    f"dc Vin {low} {high} {(high-low)/64}\nwrdata trace.dat i(vdd) {expr}"
                )
            )

        def read(raw):
            rows = values(raw["trace.dat"])
            if len(rows) != 65 or any(len(r) != 9 for r in rows):
                raise ValueError("short ADC ramp")
            codes = [sum(d > 0 for d in r[2:]) for r in rows]
            centers = rows[4::8]
            return dict(
                codes=codes,
                monotone=codes == sorted(codes),
                missing_codes=sorted(set(range(8)) - set(codes)),
                center_margin_V=min(abs(d) for r in centers for d in r[2:]),
                bank_power_W=-v * sum(r[1] for r in rows) / len(rows),
            )

        return task(
            "seven comparator input pairs",
            "tail_A",
            i,
            "center_margin_V",
            (0.012, 0.022, 0.032)[scenario],
            1,
            "Bias seven matched differential pairs from an eight-section ladder. More tail current raises transconductance and voltage separation at bin centers. Check thermometer codes and bank power.",
        )

    if name in ("DAC", "PGA"):

        def switch(tag, a, b, condition):
            return f"""Bg{tag} g{tag} 0 v=({condition})?{v}:0
Bb{tag} b{tag} 0 v={v}-v(g{tag})
Xn{tag} {a} g{tag} {b} 0 {n} w={w} l=.5
Xp{tag} {a} b{tag} {b} vdd {p} w={2*w} l=.5
"""

        if name == "DAC":
            load = (40, 80, 160)[scenario] * 1000
            sizing.update(load_ohm=load)

            def deck(r):
                text = f"Vcode code 0 0\nRload o3 0 {load}\nRterm o0 0 {2*r}\n"
                for j in range(4):
                    if j:
                        text += f"Rs{j} o{j-1} o{j} {r}\n"
                    bit = f"(floor(v(code)/{2**j})-2*floor(v(code)/{2**(j+1)}))"
                    text += f"Rr{j} o{j} a{j} {2*r}\n"
                    text += switch(f"h{j}", f"a{j}", "vdd", bit + ">0.5")
                    text += switch(f"l{j}", f"a{j}", "0", bit + "<0.5")
                return text + control("dc Vcode 0 15 1\nwrdata trace.dat v(o3) i(vdd)")

            def read(raw):
                rows = values(raw["trace.dat"])
                y = [r[1] for r in rows]
                if len(y) != 16:
                    raise ValueError("short DAC sweep")
                lsb = (y[-1] - y[0]) / 15
                return dict(
                    outputs_V=y,
                    full_scale_V=y[-1],
                    monotone=all(a < b for a, b in zip(y, y[1:])),
                    peak_inl_LSB=max(
                        abs((x - y[0]) / lsb - k) for k, x in enumerate(y)
                    ),
                    peak_dnl_LSB=max(abs((b - a) / lsb - 1) for a, b in zip(y, y[1:])),
                )

            return task(
                "R-2R transmission gate NMOS",
                "ladder_R_ohm",
                18000,
                "full_scale_V",
                0.84 * v,
                -1,
                "Preserve the 2:1 ladder ratio. Lower ladder impedance reduces load attenuation. Check all sixteen codes for switch-induced nonlinearity.",
            )
        vin = (0.04, 0.045, 0.05)[scenario] * v
        sizing.update(input_V=vin)

        def deck(r):
            text = (
                f"Vcode code 0 0\nVin in 0 {vin}\nEop out 0 in fb 1e5\nRf out fb {r}\n"
            )
            for j in range(4):
                text += f"Rg{j} fb a{j} {400000/(2**(j+1)-1)}\n"
                text += switch(str(j), f"a{j}", "0", f"abs(v(code)-{j})<.5")
            return text + control("dc Vcode 0 3 1\nwrdata trace.dat v(out) v(fb)")

        def read(raw):
            y = [r[1] / vin for r in values(raw["trace.dat"])]
            if len(y) != 4:
                raise ValueError("short PGA sweep")
            return dict(
                gains_V_per_V=y,
                high_gain=y[-1],
                worst_gain_error_pct=100
                * max(abs(x / (2 ** (j + 1)) - 1) for j, x in enumerate(y)),
            )

        return task(
            "feedback selector NMOS",
            "Rf_ohm",
            300000,
            "high_gain",
            16,
            1,
            "Select one lower feedback arm at a time. Switch resistance reduces gain most at the smallest arm. Trim the common feedback resistor and check all four settings.",
        )

    if name != "PLL":
        raise KeyError(name)
    # Phase in cycles, frequency in Hz. Capacitor current integrates VCO frequency.
    # Sense the available mirror current at midrail to scale the averaged detector.
    fref = (4, 5, 6)[scenario] * 1e6
    sizing.update(reference_Hz=fref, divider=4, free_running_Hz=3.6 * fref)

    def deck(r):
        return f"""Ibias vdd vb {i}
Xref vb vb 0 0 {n} w={w} l=.5
Vsense vdd m {v/2}
Xcp m vb 0 0 {n} w={w} l=.5 m=4
Bref ref 0 v=time*{fref}
Berr err 0 v=v(ref)-v(phi)/4
Bpump 0 ctrl i=i(Vsense)*tanh(v(err))
Rzero ctrl f {r}
Cint f 0 20p ic=0
Cripple ctrl 0 1p ic=0
Bfreq freq 0 v={3.6*fref}+10e6*v(ctrl)
Bosc 0 phi i=v(freq)
Cphi phi 0 1 ic=0
Bout clk 0 v={v/2}*(1+sin(6.283185307179586*v(phi)))
""" + control(
            "tran 2n 12u uic\nwrdata trace.dat v(err) v(freq) v(ctrl) v(clk) i(Vsense)"
        )

    def read(raw):
        rows = values(raw["trace.dat"])
        if rows[-1][0] < 11.99e-6:
            raise ValueError("truncated transient")
        tail = [r for r in rows if r[0] >= 10e-6]
        bad = [r[0] for r in rows if abs(r[2] / (4 * fref) - 1) > 0.01]
        return dict(
            settling_s=max(bad, default=0),
            final_Hz=tail[-1][2],
            peak_phase_error_cycles=max(abs(r[1]) for r in rows),
            tail_frequency_error=max(abs(r[2] / (4 * fref) - 1) for r in tail),
            tail_phase_error_cycles=max(abs(r[1]) for r in tail),
            clock_pp_V=max(r[4] for r in tail) - min(r[4] for r in tail),
            mirror_A=tail[-1][5],
        )

    return task(
        "pump reference and 4x sink",
        "loop_zero_ohm",
        9000,
        "settling_s",
        2.5e-6,
        -1,
        "Use a diode reference and 4x current mirror for detector gain. Increase the series zero resistance in the underdamped region. Measure the last excursion outside 1% of four times the reference and check residual phase error.",
    )


# Independent textbook cells provide basic coverage even when every compensated
# amplifier is grouped into a single family. Do not count bias or load variants.
BASIC = """common_source source_degeneration common_gate source_follower cascode
diode_load current_mirror cascode_mirror widlar_source differential_pair mirror_ota
cmos_inverter transmission_gate ring_oscillator shunt_feedback""".split()


def basic(name, cfg, point, scenario):
    n, p = (cfg.class_to_subckt[k] for k in ("nmos", "pmos"))
    v = cfg.vdd_nom
    i = (5, 10, 20)[scenario] * 1e-6
    w = round(max(0.5, min(30, i / point["Id_W_A_per_um"])), 3)
    g = point["VGS_abs_V"]
    sizing = dict(role="NMOS unit", W_um=w, estimate_A=i, gate_estimate_V=g)

    def task(knob, initial, metric, target, sign, why):
        return dict(
            knob=knob,
            initial=initial,
            metric=metric,
            target=target,
            direction=sign,
            files=["trace.dat"],
            sizing=sizing,
            deck=deck,
            read=read,
            rationale=why,
        )

    def nf(label, d, gate, s="0"):
        return f"Xn{label} {d} {gate} {s} 0 {n} w={w} l=1\n"

    def pf(label, d, gate):
        return f"Xp{label} {d} {gate} vdd vdd {p} w={2*w} l=1\n"

    if name == "ring_oscillator":

        def deck(cap):
            stages = ""
            for j in range(3):
                prev, node = f"z{(j-1)%3}", f"z{j}"
                stages += (
                    nf(j, node, prev) + pf(j, node, prev) + f"C{j} {node} 0 {cap}\n"
                )
            return (
                stages
                + f".ic v(z0)={v} v(z1)=0 v(z2)=0\n"
                + control("tran .1n 500n uic\nwrdata trace.dat v(z0) i(vdd)")
            )

        def read(raw):
            rows = values(raw["trace.dat"])
            crossings = [b[0] for a, b in zip(rows, rows[1:]) if a[1] < v / 2 <= b[1]]
            if len(crossings) < 5 or rows[-1][0] < 499e-9:
                raise ValueError("too few oscillator periods")
            return dict(
                frequency_Hz=(len(crossings) - 3) / (crossings[-1] - crossings[2]),
                swing_V=max(r[1] for r in rows) - min(r[1] for r in rows),
            )

        return task(
            "stage_load_F",
            w * 1e-13,
            "frequency_Hz",
            (60, 90, 120)[scenario] * 1e6,
            -1,
            "Three inverters provide odd inversion. Increase load on every stage to lengthen the period. Discard the first two rising intervals.",
        )

    if name == "transmission_gate":

        def deck(cap):
            return (
                f"Vin in 0 pulse(0 {v*.7} 1n 20p 20p 100n 200n)\n"
                + nf(1, "out", "vdd", "in")
                + f"Xp out 0 in vdd {p} w={w*2} l=1\n"
                + f"Csample out 0 {cap}\n"
                + control("tran 20p 80n\nwrdata trace.dat v(out)")
            )

        def read(raw):
            rows = values(raw["trace.dat"])
            return dict(
                delay_s=next(t for t, y in rows if y >= 0.35 * v) - 1e-9,
                final_V=rows[-1][1],
            )

        return task(
            "sample_F",
            w * 1e-12,
            "delay_s",
            (1, 2, 3)[scenario] * 1e-9,
            1,
            "Parallel NMOS and PMOS pass a 0.7 VDD step. Size sampling capacitance against the measured half-step delay.",
        )

    if name in ("current_mirror", "cascode_mirror", "widlar_source"):

        def deck(current):
            cas = name == "cascode_mirror"
            wid = name == "widlar_source"
            text = f"Iref vdd {'top' if cas else 'b'} {current}\nVtest out 0 {v*.8}\n"
            text += nf(1, "b", "b") + nf(
                2, "x" if cas else "out", "b", "s" if wid else "0"
            )
            if cas:
                text += nf(3, "top", "top", "b") + nf(4, "out", "top", "x")
            if wid:
                text += "Rs s 0 5k\n"
            return text + control(
                f"dc Vtest {v*.4} {v*.8} {v*.1}\nwrdata trace.dat i(vtest) v(b)"
            )

        def read(raw):
            rows = values(raw["trace.dat"])
            if len(rows) != 5:
                raise ValueError("short current source sweep")
            return dict(
                delivered_A=-rows[-1][1],
                bias_V=rows[-1][2],
                current_span_A=abs(rows[-1][1] - rows[0][1]),
            )

        why = {
            "current_mirror": "A shared gate copies the reference. Check sensitivity to drain voltage.",
            "cascode_mirror": "Stack the two branches to hold the lower drains near equal potential. Check output compliance.",
            "widlar_source": "Source resistance reduces output VGS. Increase the reference to offset degeneration.",
        }
        return task("reference_A", 0.7 * i, "delivered_A", i, 1, why[name])

    # DC operating point plus small-signal gain at three decades.
    def read(raw):
        rows = values(raw["trace.dat"])
        if len(rows) != 3:
            raise ValueError("short AC sweep")
        return dict(
            output_V=rows[0][1],
            power_W=rows[0][2] * v,
            gain_1k_dB=rows[0][3],
            gain_100k_dB=rows[2][3],
        )

    def deck(x):
        text = f"Vin in 0 {g} AC 1\n"
        if name in ("common_source", "source_degeneration", "cascode", "common_gate"):
            text += f"Rd vdd out {x}\n"
            if name == "cascode":
                text += (
                    nf(1, "mid", "in")
                    + nf(2, "out", "bc", "mid")
                    + f"Vb bc 0 {g+.22*v}\n"
                )
            elif name == "common_gate":
                text = f"Rd vdd out {x}\nVg gate 0 {g}\nVin in 0 0 AC 1\n" + nf(
                    1, "out", "gate", "in"
                )
            elif name == "source_degeneration":
                text += nf(1, "out", "in", "s") + "Rs s 0 4500\n"
            else:
                text += nf(1, "out", "in")
        elif name == "source_follower":
            text = (
                f"Vin in 0 {g+.25*v} AC 1\n"
                + nf(1, "vdd", "in", "out")
                + f"Rs out 0 {x}\n"
            )
        elif name == "diode_load":
            text += nf(1, "out", "in") + f"Xp out out vdd vdd {p} w={x} l=1\n"
        elif name in ("differential_pair", "mirror_ota"):
            text = f"Vin in 0 {v*.65} AC 1\nVref ref 0 {v*.65}\nIt tail 0 {x}\n"
            text += nf(1, "left", "in", "tail") + nf(2, "out", "ref", "tail")
            if name == "mirror_ota":
                text += pf(1, "left", "left") + pf(2, "out", "left")
            else:
                text += f"Rl vdd left {.45*v/i}\nRr vdd out {.45*v/i}\n"
        elif name == "cmos_inverter":
            text = f"Vin in 0 {x} AC 1\n" + nf(1, "out", "in") + pf(1, "out", "in")
        elif name == "shunt_feedback":
            text = f"Vin in 0 {v*.4} AC 1\nRin in gate 50k\nRf gate out {x}\n"
            text += nf(1, "out", "gate") + pf(1, "out", "gate")
        else:
            raise KeyError(name)
        return (
            text
            + "Cl out 0 1p\n"
            + control(
                "op\nlet vo=v(out)\nlet draw=-i(vdd)\nac dec 1 1k 100k\n"
                "let y=0*real(v(out))+op1.vo\nlet a=0*real(v(out))+op1.draw\n"
                "wrdata trace.dat y a vdb(out)"
            )
        )

    if name in ("differential_pair", "mirror_ota"):
        reason = (
            "The mirror converts differential current to a single-ended voltage."
            if name == "mirror_ota"
            else "Resistive loads convert differential branch currents into opposing voltages."
        )
        return task(
            "tail_A",
            i,
            "power_W",
            2 * i * v,
            1,
            reason + " Trim tail current for power and inspect AC gain.",
        )
    if name == "source_follower":
        return task(
            "source_R_ohm",
            0.14 * v / i,
            "output_V",
            0.18 * v,
            1,
            "A larger source resistance reduces required VGS and raises the follower output.",
        )
    if name == "diode_load":
        return task(
            "PMOS_W_um",
            w,
            "output_V",
            0.54 * v,
            1,
            "Increase the diode-connected PMOS width to carry the same current at smaller VSG.",
        )
    if name == "cmos_inverter":
        return task(
            "input_bias_V",
            0.48 * v,
            "output_V",
            0.5 * v,
            -1,
            "Move the inverter toward its switching point. A steep transfer makes bracketing useful.",
        )
    if name == "shunt_feedback":
        return task(
            "feedback_R_ohm",
            80000,
            "gain_1k_dB",
            12,
            1,
            "The feedback to input resistance ratio sets inverting gain when loop gain is high.",
        )
    why = {
        "cascode": "The upper gate holds the input drain away from output variations.",
        "common_gate": "Drive the source with a fixed gate to obtain noninverting voltage gain.",
        "source_degeneration": "Source feedback reduces branch current and gain.",
        "common_source": "Drain current develops an inverted voltage across the load.",
    }
    return task(
        "drain_R_ohm",
        0.3 * v / i,
        "output_V",
        0.5 * v,
        -1,
        why[name] + " Adjust drain resistance to reserve swing on both sides.",
    )
