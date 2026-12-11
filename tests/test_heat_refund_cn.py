import datetime as dt
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import heat_refund_cn as h  # noqa: E402

S = (dt.date(2026, 11, 15), dt.date(2027, 3, 15))  # 121 天


def m(at, t, room="主卧", height=None, signed="是"):
    return {"at": h.parse_dt(at), "room": room, "temp": t, "height": height, "device": "X", "signed": signed}


class Ratio(unittest.TestCase):
    def r(self, k, t):
        return h.ratio_for(h.RULES[k], t, h.RULES[k]["std"])

    def test_xinjiang(self):
        self.assertEqual(self.r("xinjiang", 20.0), 0)
        self.assertEqual(self.r("xinjiang", 18.0), 0.5)   # 18 含在 50% 档
        self.assertEqual(self.r("xinjiang", 17.9), 1.0)

    def test_heilongjiang(self):
        self.assertEqual(self.r("heilongjiang", 16.0), 0.5)
        self.assertEqual(self.r("heilongjiang", 15.9), 1.0)

    def test_tianjin_deficit(self):
        self.assertEqual(self.r("tianjin", 16.0), 0.1)    # 低 2℃（含）
        self.assertEqual(self.r("tianjin", 15.9), 0.5)
        self.assertEqual(self.r("tianjin", 12.0), 0.5)    # 低 6℃（含）
        self.assertEqual(self.r("tianjin", 11.9), 1.0)

    def test_beijing_strict(self):
        self.assertEqual(self.r("beijing", 16.1), 0.4)
        self.assertEqual(self.r("beijing", 16.0), 0.6)    # 低 2℃（含）以上
        self.assertEqual(self.r("beijing", 14.0), 1.0)    # 低 4℃（含）以上

    def test_jilin(self):
        self.assertEqual(self.r("jilin_city", 16.0), 0.3)
        self.assertEqual(self.r("jilin_city", 14.0), 0.6)
        self.assertEqual(self.r("jilin_city", 13.9), 1.0)


class Calc(unittest.TestCase):
    def test_xinjiang_from_report(self):
        t = [m("2026-12-02 19:00", 17.0), m("2026-12-06 19:00", 20.5)]
        r = h.calc("xinjiang", 1210, t, report=h.parse_dt("2026-12-01 08:00"), season=S)
        # 1210/121=10 元/天，12-01～12-05 共 5 天 ×100%
        self.assertAlmostEqual(r["total"], 50.0)

    def test_xinjiang_window_invalid(self):
        t = [m("2026-12-02 13:00", 17.0)]
        r = h.calc("xinjiang", 1210, t, season=S)
        self.assertEqual(r["total"], 0)
        self.assertTrue(any("不作数" in w for w in r["warn"]))

    def test_liaoning_double_and_cap(self):
        t = [m("2026-12-02 19:00", 17.0), m("2026-12-06 19:00", 18.5)]
        r = h.calc("liaoning", 1210, t, report=h.parse_dt("2026-12-01 08:00"), season=S)
        self.assertAlmostEqual(r["total"], 100.0)  # 5 天 × 10 × 2
        t = [m("2026-11-16 19:00", 10.0)]
        r = h.calc("liaoning", 1210, t, report=h.parse_dt("2026-11-15 08:00"), season=S)
        self.assertAlmostEqual(r["total"], 1210.0)  # 封顶当期热费

    def test_liaoning_grace(self):
        t = [m("2026-12-01 19:00", 17.0), m("2026-12-02 07:00", 18.2)]
        r = h.calc("liaoning", 1210, t, report=h.parse_dt("2026-12-01 18:00"), season=S)
        self.assertEqual(r["total"], 0)

    def test_tianjin_partial_day(self):
        t = [m("2026-12-01 20:00", 15.0), m("2026-12-04 08:00", 18.0)]
        r = h.calc("tianjin", 1210, t, season=S)
        # 60 小时 → 2 个整 24 小时，低 3℃ → 50%
        self.assertAlmostEqual(r["total"], 10.0)

    def test_tianjin_unsigned(self):
        t = [m("2026-12-01 20:00", 17.5, signed="否"), m("2026-12-03 20:00", 18.5)]
        r = h.calc("tianjin", 1210, t, season=S)
        self.assertAlmostEqual(r["total"], 20.0)  # 2 天 × 100%

    def test_jilin_monthly(self):
        t = [m("2026-12-03 19:00", 17.0), m("2026-12-10 19:00", 16.0), m("2026-12-20 19:00", 16.4)]
        r = h.calc("jilin_city", 1210, t, season=S)
        # 平均 16.47 → 30%；12 月 31 天热费 310
        self.assertAlmostEqual(r["total"], 93.0)

    def test_beijing_rooms_and_outdoor(self):
        t = [m("2026-12-01 19:00", 15.0), m("2026-12-04 19:00", 18.0)]
        od = {dt.date(2026, 12, 2): -10.0}
        r = h.calc("beijing", 1210, t, season=S, area=100, room_area=50, outdoor=od)
        # 1210/121=10 元/天 ×0.5 面积 → 5；低 3℃ → 60%；3 天减 1 天免责
        self.assertAlmostEqual(r["total"], 6.0)

    def test_beijing_minus8_exempt(self):
        # 示范文本第七条 (3)④：室外日均低于 -7.6℃ 免责，-8℃ 那天不退
        t = [m("2026-12-01 19:00", 15.0), m("2026-12-04 19:00", 18.0)]
        od = {dt.date(2026, 12, 2): -8.0}
        r = h.calc("beijing", 1210, t, season=S, area=100, room_area=50, outdoor=od)
        self.assertAlmostEqual(r["total"], 6.0)
        od = {dt.date(2026, 12, 2): -7.0}
        r = h.calc("beijing", 1210, t, season=S, area=100, room_area=50, outdoor=od)
        self.assertAlmostEqual(r["total"], 9.0)

    def test_beijing_fixed_within_24h(self):
        # 报修后 24 小时内调好，不计退费天数
        t = [m("2026-12-01 19:00", 15.0), m("2026-12-02 08:00", 18.5)]
        r = h.calc("beijing", 1210, t, season=S, area=100, room_area=50,
                   report=h.parse_dt("2026-12-01 10:00"))
        self.assertEqual(r["total"], 0.0)

    def test_xian_base(self):
        t = [m("2026-12-01 19:00", 17.0), m("2026-12-02 19:00", 18.0)]
        r = h.calc("xian", 1210, t, season=S, base_ratio=0.3)
        self.assertAlmostEqual(r["total"], 1.4)  # 7 元/天 × 20%


class Outage(unittest.TestCase):
    def test_liaoning(self):
        r = h.outage_calc("liaoning", 1210, h.parse_dt("2026-12-01 08:00"), h.parse_dt("2026-12-03 09:00"), S)
        self.assertAlmostEqual(r["total"], 40.0)

    def test_heilongjiang_under_48(self):
        r = h.outage_calc("heilongjiang", 1210, h.parse_dt("2026-12-01 08:00"), h.parse_dt("2026-12-03 07:00"), S)
        self.assertEqual(r["total"], 0)

    def test_cli(self):
        self.assertEqual(h.main(["rules"]), 0)


if __name__ == "__main__":
    unittest.main()
