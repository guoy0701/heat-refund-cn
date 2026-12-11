#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""heat-refund-cn：供暖室温不达标退费计算与测温单核对（按各地条例/办法）

只用 Python 3.8+ 标准库。规则在本文件 RULES 里逐条手写，每条都写了出处和可信度。
用法见 README.md 或 python heat_refund_cn.py -h

免责声明：退费以当地现行条例、供用热合同和主管部门认定为准；本工具只帮你算账、查测温单毛病。
"""
import argparse
import csv
import datetime as dt
import io
import os
import sys

VERSION = "0.1.0"

# ---------------------------------------------------------------------------
# 规则
#   std        住宅卧室、起居室最低室温（℃）
#   tiers      [(相对 std 的偏移, 比较符, 退费比例)]，从高到低依次匹配；都不满足时用 floor
#              例：新疆 (-2, ">=", 0.5) 表示 t >= 20-2=18 时退 50%
#   floor      最低一档比例
#   mult       倍数（辽宁是日标准热费的两倍）
#   basis      season_daily=热费总额/供热期天数；fixed120=热费总额/120；monthly_avg=吉林市按月三次平均
#   start      report=从告知/投诉日起算；first_fail=从第一次测温不达标起算
#   grace_h    告知（或测温）后多少小时内修好就不退
#   no_window  测温不得在这个时段（含起点，不含终点，单位：时）
#   height     测点离地高度范围（m）
#   cap        退费总额不超过当期热费
#   outage     停热退费：(超过多少小时, 倍数, 说明)
#   level      原文=看过官方原文；官方解读=政府网站/官方媒体转述；媒体转述=只有新闻或本地宝
# ---------------------------------------------------------------------------
RULES = {
    "xinjiang": {
        "name": "新疆（自治区城镇供热条例，2026-10-01 施行）",
        "std": 20.0,
        "tiers": [(-2, ">=", 0.5)], "floor": 1.0, "mult": 1,
        "basis": "season_daily", "start": "report", "grace_h": 0,
        "no_window": (12, 16), "height": (1.4, 1.5), "cap": False,
        "outage": (24, 2, "热源或供热单位原因停热超过 24 小时：按日标准热价折算，供热期结束后两倍退还（第二十二条）"),
        "measure_due_h": 24,
        "notes": [
            "第二十九条：18℃（含）～20℃ 退日标准热费 50%，低于 18℃ 退 100%；从收到告知之日到测温达标之日。",
            "测温不得安排在 12 时至 16 时（双方另有约定的除外）；测点为房间对角线交点、离地 1.4～1.5 m。",
            "前提：室外不低于设计最低温度、围护结构符合建成时的设计规范、户内系统正常（第十九条）。",
            "测温达标的，复测费用户出；不达标的，供热单位出。",
        ],
        "src": "新疆维吾尔自治区城镇供热条例（自治区司法厅公布文本）",
        "url": "https://sft.xinjiang.gov.cn/xjsft/flfggz/202608/b4df4c0d6d9e4570a3cd1b5a77e41d40.shtml",
        "level": "原文",
    },
    "heilongjiang": {
        "name": "黑龙江（省城市供热条例，2021-10-29 修改）",
        "std": 20.0,
        "tiers": [(-4, ">=", 0.5)], "floor": 1.0, "mult": 1,
        "basis": "season_daily", "start": "report", "grace_h": 48,
        "no_window": (10, 14), "height": (1.4, 1.4), "cap": False,
        "outage": (48, 2, "供热单位原因停热 48 小时以上、室温不达标：按日双倍退还（媒体转述）"),
        "measure_due_h": None,
        "notes": [
            "第三十四条第三款：低于 20℃、高于 16℃（含 16℃）按日退日标准热费 50%；低于 16℃ 退 100%。",
            "第三十五条：在 10 时至 14 时之外的时段测温，用检定合格的器具。",
            "热源单位原因的，供热单位先行赔付再追偿；退费在一个月内办（媒体转述）。",
            "注意：草案曾有 30%/50%/100% 三档，最终文本没有采用，网上还有人引用草案。",
        ],
        "src": "新华网/新浪 2021-10-29 报道修改后条文；哈尔滨本地宝转载",
        "url": "https://news.sina.com.cn/c/2021-10-29/doc-iktzscyy2486219.shtml",
        "level": "官方解读",
    },
    "liaoning": {
        "name": "辽宁（省城市供热条例，2022-09-21 修订，2022-11-01 施行）",
        "std": 18.0,
        "tiers": [], "floor": 1.0, "mult": 2,
        "basis": "season_daily", "start": "report", "grace_h": 24,
        "no_window": (10, 14), "height": None, "cap": True,
        "outage": (24, 2, "连续停热超过 24 小时：自停热之日至恢复供热之日，按日退日标准热费两倍，总额不超过当期热费（第二十四条）"),
        "measure_due_h": 12,
        "notes": [
            "第二十五条：自被告知之时起超过 24 小时仍未达标的，自被告知之日至测温达标之日，按日退日标准热费的两倍，总额不超过当期热费。",
            "供热单位要在被告知后 12 小时内上门测温；测温避开 10 时至 14 时。",
            "第四十八条：日标准热费 = 应交热费总额 ÷ 年度供热期天数。",
            "网上流传的“16～18℃ 退 40%、16℃ 以下全退”出自辽住建〔2016〕121 号，早于现行条例。",
        ],
        "src": "辽宁日报 2022-10-02 刊登条例全文",
        "url": "http://epaper.lnd.com.cn/lnrbepaper/pad/con/202210/02/content_165592.html",
        "level": "原文",
    },
    "jilin_city": {
        "name": "吉林市（居民供热室温检测及热费退还办法，2021）",
        "std": 18.0,
        "tiers": [(-2, ">=", 0.3), (-4, ">=", 0.6)], "floor": 1.0, "mult": 1,
        "basis": "monthly_avg", "start": "report", "grace_h": 0,
        "no_window": (10, 14), "height": (1.4, 1.4), "cap": False,
        "outage": (48, 2, "供热经营企业原因停热 48 小时以上、室温不达标：供热期结束后两个月内按日双倍退还（第十一条）"),
        "measure_due_h": 24,
        "notes": [
            "第十条：当月三次测温平均值低于 18℃ 视为当月不达标；18～16℃（含 16）退当月热费 30%，16～14℃（含 14）退 60%，14℃ 以下退 100%。",
            "第七条：避开 10 时至 14 时，房屋中间离地 1.4 m，或设长效固定测温仪。",
            "吉林省条例第十六条只定 18℃、退费办法由各市州定；长春等地比例可能不同。",
        ],
        "src": "吉林市住房和城乡建设局公布的办法",
        "url": "https://www.jlcity.gov.cn/bmwz/zzj/zwgk/tzgg/202110/t20211027_993069.html",
        "level": "原文",
    },
    "tianjin": {
        "name": "天津（供热采暖费退还管理规定，建公用〔2010〕1194号）",
        "std": 18.0,
        "tiers": [(-2, ">=", 0.1), (-6, ">=", 0.5)], "floor": 1.0, "mult": 1,
        "basis": "season_daily", "start": "first_fail", "grace_h": 24,
        "no_window": None, "height": None, "cap": False,
        "outage": None,
        "measure_due_h": None,
        "notes": [
            "第五条：低于标准 2℃（含）以内退 10%，2℃（不含）～6℃（含）退 50%，超过 6℃ 退 100%；超过 24 小时仍未解决才退，不足 24 小时部分不计天数。",
            "测温后 24 小时内达标的不退；但这种情况连续出现，整个时段都要退。",
            "供热单位不测温、不出示检定证书、不在测温单上签字、不给用户留单的，视为不达标，按 100% 退（第五条第三项）。",
            "标准温度 18℃ 出自《天津市供热用热条例》；合同约定温度更高的按合同。",
        ],
        "src": "天津市城市管理委员会政务公开",
        "url": "https://csgl.tj.gov.cn/zwgk_57/xzcwj/CGWWJ/202012/t20201204_4346018.html",
        "level": "原文",
    },
    "beijing": {
        "name": "北京（居民供热采暖合同示范文本·按面积计费版 BF-2022-0501）",
        "std": 18.0,
        "tiers": [(-2, ">", 0.4), (-4, ">", 0.6)], "floor": 1.0, "mult": 1,
        "basis": "season_daily", "start": "report", "grace_h": 24,
        "no_window": None, "height": None, "cap": False,
        "outage": None,
        "measure_due_h": 6,
        "rooms_area": True, "outdoor_exempt": -7.6,
        "notes": [
            "《北京市供热采暖管理办法》本身不写退费比例，比例在合同示范文本第七条：低于约定温度 2℃ 之内退 40%，2℃（含）～4℃ 退 60%，4℃（含）以上退 100%。",
            "退费额 = 日热费单价 × 不达标的卧室、起居室计费面积 × 不达标天数 × 比例；日热费单价 = 采暖费总额 ÷（本采暖期法定供热天数 × 计费面积），法定供热期 11-15～次年 03-15（含两端 121 天）。",
            "先报修，供热单位 6 小时内入户测温；自报修之时起 24 小时内调好的不计退费天数，24 小时内没调好的，自报修当日起算到达标日止。",
            "室外日平均气温低于 -7.6℃ 的天数，供热单位免予承担违约责任（示范文本第七条 (3)④）。",
            "双方可各自委托第三方检测机构测室温，数据不一致以用户委托的为准；温度不达标的检测费由供热单位承担，达标的由用户承担。",
        ],
        "src": "北京市城管委、市市场监管局《北京市居民供热采暖合同（按面积计费版）》示范文本；首都之窗 2026-10-27“集中供暖退费”",
        "url": "https://www.beijing.gov.cn/fuwu/bmfw/bmzt/2023gn/ywbl/gntf/202610/t20261027_4920441.html",
        "level": "原文",
    },
    "neimenggu": {
        "name": "内蒙古（自治区城镇供热条例，2022-10-15 施行）",
        "std": 18.0,
        "tiers": [], "floor": 1.0, "mult": 1,
        "basis": "season_daily", "start": "report", "grace_h": 0,
        "no_window": None, "height": (1.2, 1.5), "cap": False,
        "outage": (24, 1, "热源或供热单位原因连续停热超过 24 小时：自停热之日起按日退还热费"),
        "measure_due_h": 12,
        "notes": [
            "第二十三条：符合国家建筑节能标准的居住建筑，室温全天不低于 18℃；盟市可以定更高的地方标准。",
            "第二十五条：供热单位原因不达标的，退还自投诉之日至达标之日的热费（全额，不分档）。",
            "供热单位 12 小时内、主管部门 24 小时内组织测温；测点为对角线中心离地 1.2～1.5 m，以 24 小时为一个检测时段。",
            "2020 版是“48 小时仍未改正才退”，2022 版去掉了 48 小时宽限。",
        ],
        "src": "内蒙古自治区住房和城乡建设厅、乌海市住建局转载修订条例",
        "url": "https://zjt.nmg.gov.cn/zwgk/zcfg/202210/t20221026_2157392.html",
        "level": "官方解读",
    },
    "shijiazhuang": {
        "name": "石家庄（供热用热条例＋市供热事务中心退费口径）",
        "std": 18.0,
        "tiers": [(-2, ">=", 0.1), (-6, ">=", 0.5)], "floor": 1.0, "mult": 1,
        "basis": "season_daily", "start": "first_fail", "grace_h": 0,
        "no_window": None, "height": None, "cap": False,
        "outage": (24, 1, "供热单位原因停热超过 24 小时：退还不达标天数的热费"),
        "measure_due_h": 12,
        "notes": [
            "市供热事务中心 2023-11 口径：16～17.9℃ 退 10%，12～15.9℃ 退 50%，12℃ 以下退 100%，按实测平均温度。",
            "条例第二十八条：卧室、起居室全天不低于 18℃；第二十九条：12 小时内提供测温服务。",
            "比例出自新闻和事务中心答复，没看到条例原文写比例；也有供热公司按旧规退 20% 的报道。",
        ],
        "src": "新华网河北频道 2023-11-24",
        "url": "http://www.he.xinhuanet.com/20231124/5c42eaf5d6c0417d8e69d617d52e798e/c.html",
        "level": "媒体转述",
    },
    "xian": {
        "name": "西安（市集中供热条例第三十五条）",
        "std": 18.0,
        "tiers": [(-2, ">=", 0.2), (-4, ">=", 0.5)], "floor": 1.0, "mult": 1,
        "basis": "season_daily", "start": "first_fail", "grace_h": 0,
        "no_window": None, "height": None, "cap": False,
        "outage": None,
        "measure_due_h": None,
        "base_fee": True,
        "notes": [
            "第三十五条：按双方确认的不达标天数，去除基本热费后退：16～18℃ 退 20%，14～16℃ 退 50%，14℃ 以下全退。",
            "去除基本热费：用 --base-ratio 填当地基本热费占比（本工具不预设）。",
            "供热期结束后到 6 月 30 日前通知用户办理；依据是物业、业主、热力公司三方确认的测温表。",
        ],
        "src": "央广网 2017-12-18 报道条例通过；西安本地宝",
        "url": "http://www.cnr.cn/sxpd/shgl/20171218/t20171218_524066465.shtml",
        "level": "媒体转述",
    },
    "jinan": {
        "name": "济南（居民住宅供热室温检测及退费规定）",
        "std": 18.0,
        "tiers": [(-4, ">=", 0.5)], "floor": 1.0, "mult": 1,
        "basis": "fixed120", "start": "first_fail", "grace_h": 0,
        "no_window": None, "height": None, "cap": False,
        "outage": None,
        "measure_due_h": 24,
        "notes": [
            "14～18℃（含 14℃）退日采暖费 50%，14℃ 以下退 100%；日采暖费 = 采暖费总额 ÷ 120。",
            "山东省供热条例只定 18℃、退费办法由各市县定：潍坊 16～18℃ 退 50%（另有测温要求关门窗 2 小时、离地 1 m），枣庄 16～18℃ 退 20%。",
            "供热期结束后一个月内主动联系用户退费。",
        ],
        "src": "大众网、齐鲁网报道济南退费规定",
        "url": "http://sd.dzwww.com/sdnews/201711/t20171120_16679116.htm",
        "level": "媒体转述",
    },
}

DEFAULT_SEASON = ("11-15", "03-15")


# ---------------------------------------------------------------------------
def parse_dt(s):
    s = s.strip().replace("/", "-").replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(s, fmt)
        except ValueError:
            pass
    raise ValueError("看不懂的时间：%r（写成 2026-12-01 19:30）" % s)


def parse_season(s, ref_year):
    """'2026-11-15:2027-03-15' 或省略（默认 11-15～次年 03-15）。返回 (start_date, end_date)，两端都算供热日。"""
    if s:
        a, b = s.split(":")
        return parse_dt(a).date(), parse_dt(b).date()
    y = ref_year
    return dt.date(y, 11, 15), dt.date(y + 1, 3, 15)


def season_days(season):
    return (season[1] - season[0]).days + 1


def ratio_for(rule, t, std):
    if t >= std:
        return 0.0
    for off, op, r in rule["tiers"]:
        thr = std + off
        if (op == ">=" and t >= thr - 1e-9) or (op == ">" and t > thr + 1e-9):
            return r
    return rule["floor"]


def check_measure(rule, m):
    """返回这次测温的问题列表（空=有效）"""
    probs = []
    w = rule.get("no_window")
    if w and w[0] <= m["at"].hour < w[1]:
        probs.append("测温时间 %s 落在不许测温的 %d～%d 时" % (m["at"].strftime("%H:%M"), w[0], w[1]))
    h = rule.get("height")
    if h and m.get("height") is not None:
        lo, hi = h
        if not (lo - 0.05 <= m["height"] <= hi + 0.05):
            probs.append("测点高度 %.2f m 不在 %s m" % (m["height"], ("%.1f" % lo) if lo == hi else "%.1f～%.1f" % (lo, hi)))
    return probs


def read_tests(path):
    """测温记录 CSV：时间, 房间, 温度[, 测点高度, 器具编号, 双方签字]。返回按时间排序的列表"""
    out = []
    with open(path, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            row = {(k or "").strip(): (v or "").strip() for k, v in row.items()}
            at = row.get("时间") or row.get("time")
            tv = row.get("温度") or row.get("temp")
            if not at or not tv:
                continue
            h = row.get("测点高度") or row.get("height") or ""
            sign = row.get("双方签字") or row.get("signed") or ""
            out.append({
                "at": parse_dt(at),
                "room": row.get("房间") or row.get("room") or "",
                "temp": float(tv),
                "height": float(h) if h else None,
                "device": row.get("器具编号") or row.get("device") or "",
                "signed": sign,
            })
    out.sort(key=lambda m: m["at"])
    return out


def read_outdoor(path):
    d = {}
    if not path:
        return d
    with open(path, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            row = {(k or "").strip(): (v or "").strip() for k, v in row.items()}
            day = row.get("日期") or row.get("date")
            t = row.get("室外日均温") or row.get("temp")
            if day and t:
                d[parse_dt(day).date()] = float(t)
    return d


def _day_temp(tests):
    """按天归并：同一天多个房间、多次测温取最低的一个（卧室、起居室任一不达标即不达标），
    时间取当天第一次测温。返回 [(datetime, temp)]"""
    by = {}
    for m in tests:
        d = m["at"].date()
        if d in by:
            by[d] = (min(by[d][0], m["at"]), min(by[d][1], m["temp"]))
        else:
            by[d] = (m["at"], m["temp"])
    return sorted(by.values())


def calc(rule_key, fee, tests, report=None, season=None, until=None, std=None,
         area=None, room_area=None, base_ratio=0.0, outdoor=None):
    """算退费。tests 已按时间排序。返回 dict（含逐日明细）"""
    rule = RULES[rule_key]
    std = rule["std"] if std is None else std
    warn, bad = [], []
    valid = []
    for m in tests:
        p = check_measure(rule, m)
        if p:
            bad.append((m, p))
        else:
            valid.append(m)
    for m, p in bad:
        warn.append("%s %s %.1f℃ 不作数：%s" % (m["at"].strftime("%m-%d %H:%M"), m["room"], m["temp"], "；".join(p)))
    if rule_key == "tianjin":
        for m in valid:
            if m["signed"] in ("否", "no", "N", "n", "0"):
                warn.append("%s 测温单供热单位没签字：按天津第五条第三项视为不达标，按 100%% 退" % m["at"].strftime("%m-%d %H:%M"))
                m["temp"] = -99.0
    ref = (report or (valid[0]["at"] if valid else dt.datetime.now()))
    if season is None:
        y = ref.year if ref.month >= 7 else ref.year - 1
        season = parse_season(None, y)
        warn.append("没给供热期，按 %s～%s 算（各地以政府公布为准，用 --season 改）" % (season[0], season[1]))
    sdays = season_days(season)
    base = fee * (1 - base_ratio)
    if rule.get("base_fee") and not base_ratio:
        warn.append("西安条例要求“去除基本热费后”再退，没给 --base-ratio，按热费全额算，结果偏大")
    if rule["basis"] == "fixed120":
        daily = base / 120.0
        basis_txt = "热费 %.2f ÷ 120 天 = %.4f 元/天" % (base, daily)
    else:
        daily = base / sdays
        basis_txt = "热费 %.2f ÷ 供热期 %d 天 = %.4f 元/天" % (base, sdays, daily)
    if rule.get("rooms_area") and area and room_area:
        daily = daily * room_area / area
        basis_txt += " × 不达标房间面积 %.2f/%.2f" % (room_area, area)
    elif rule.get("rooms_area"):
        warn.append("北京按不达标的卧室、起居室计费面积退，没给 --area/--room-area，按全部面积算，结果偏大")

    series = _day_temp(valid)
    fails = [(t, v) for t, v in series if v < std]
    passes = [(t, v) for t, v in series if v >= std]
    res = {"rule": rule_key, "name": rule["name"], "std": std, "daily": daily, "basis": basis_txt,
           "days": [], "total": 0.0, "warn": warn, "level": rule["level"], "src": rule["src"], "url": rule["url"]}
    if rule["basis"] == "monthly_avg":
        return _calc_monthly(rule, res, fee, valid, season, std)
    if not fails:
        res["warn"].append("有效测温里没有低于 %.1f℃ 的记录，不退" % std)
        return res
    first_fail = fails[0][0]
    if rule["start"] == "report" and report:
        start = min(report, first_fail)
    else:
        start = first_fail
        if rule["start"] == "report" and not report:
            warn.append("没给告知/投诉时间（--report），从第一次测温不达标算起，可能少算")
    later_pass = [t for t, v in passes if t > first_fail]
    end = later_pass[0] if later_pass else None
    if end is None:
        if until:
            end = until
        else:
            end = dt.datetime.combine(season[1], dt.time(23, 59)) + dt.timedelta(minutes=1)
            warn.append("没有达标的复测记录，也没给 --until，算到供热期结束；实际以测温达标之日为准")
    g = rule["grace_h"]
    if g:
        anchor = report if (rule["start"] == "report" and report) else first_fail
        if (end - anchor).total_seconds() <= g * 3600:
            warn.append("%d 小时内已达标，按规定不退" % g)
            return res
    day0, day1 = start.date(), end.date()
    if rule_key == "tianjin":
        n_days = int((end - start).total_seconds() // 86400)  # 不足 24 小时部分不计
        day1 = day0 + dt.timedelta(days=n_days)
    total = 0.0
    d = day0
    while d < day1:
        if d < season[0] or d > season[1]:
            d += dt.timedelta(days=1)
            continue
        # 这一天适用的温度：当天及以前最近一次不达标测温；当天之前还没测过的，用第一次
        cand = [v for t, v in fails if t.date() <= d]
        temp = cand[-1] if cand else fails[0][1]
        r = ratio_for(rule, temp, std)
        exempt = ""
        if outdoor and rule.get("outdoor_exempt") is not None and d in outdoor and outdoor[d] < rule["outdoor_exempt"]:
            r, exempt = 0.0, "室外日均 %.1f℃ 低于 %.1f℃，免责" % (outdoor[d], rule["outdoor_exempt"])
        amt = daily * r * rule["mult"]
        total += amt
        res["days"].append({"date": d, "temp": temp, "ratio": r * rule["mult"], "amount": amt, "note": exempt})
        d += dt.timedelta(days=1)
    if rule["cap"] and total > fee:
        warn.append("超过当期热费，按上限 %.2f 退" % fee)
        total = fee
    res["total"] = round(total, 2)
    res["start"], res["end"] = day0, day1
    return res


def _calc_monthly(rule, res, fee, valid, season, std):
    sdays = season_days(season)
    by_m = {}
    for m in valid:
        if m.get("synthetic"):
            continue  # --passed 只表示哪天达标，不参与月平均
        if season[0] <= m["at"].date() <= season[1]:
            by_m.setdefault((m["at"].year, m["at"].month), {}).setdefault(m["at"].date(), []).append(m["temp"])
    total = 0.0
    for ym in sorted(by_m):
        readings = [min(v) for _, v in sorted(by_m[ym].items())]
        avg = sum(readings) / len(readings)
        y, mo = ym
        first = max(season[0], dt.date(y, mo, 1))
        nxt = dt.date(y + (mo == 12), mo % 12 + 1, 1)
        last = min(season[1], nxt - dt.timedelta(days=1))
        mdays = (last - first).days + 1
        mfee = fee * mdays / sdays
        r = ratio_for(rule, round(avg, 1), std)
        note = ""
        if len(readings) < 3:
            note = "当月只有 %d 次测温，办法要求三次平均" % len(readings)
        amt = mfee * r
        total += amt
        res["days"].append({"date": first, "temp": round(avg, 2), "ratio": r, "amount": amt,
                            "note": ("当月热费 %.2f（%d 天）" % (mfee, mdays)) + ("；" + note if note else "")})
    res["basis"] = "按月：当月热费 = 热费总额 × 当月供热天数 ÷ 供热期 %d 天；当月三次测温平均" % sdays
    res["total"] = round(total, 2)
    return res


def outage_calc(rule_key, fee, frm, to, season):
    rule = RULES[rule_key]
    o = rule.get("outage")
    sdays = season_days(season)
    daily = fee / sdays
    hours = (to - frm).total_seconds() / 3600.0
    if not o:
        return {"name": rule["name"], "hours": hours, "total": None,
                "text": "本工具没收录这个地方的停热退费条文，按供用热合同或问主管部门"}
    thr, mult, txt = o
    if hours <= thr:
        return {"name": rule["name"], "hours": hours, "total": 0.0, "text": "停热 %.1f 小时，没超过 %d 小时，不退。%s" % (hours, thr, txt)}
    days = max(1, (to.date() - frm.date()).days)
    total = daily * days * mult
    if rule.get("cap") and total > fee:
        total = fee
    return {"name": rule["name"], "hours": hours, "days": days, "daily": daily, "mult": mult,
            "total": round(total, 2), "text": txt}


# ---------------------------------------------------------------------------
def fmt_ratio(r):
    return ("%d%%" % round(r * 100)) if r else "0"


def tier_text(rule, std=None):
    std = rule["std"] if std is None else std
    parts = []
    hi = std
    for off, op, r in rule["tiers"]:
        thr = std + off
        parts.append("%s℃～%s℃%s 退 %s" % (fmt_t(thr), fmt_t(hi), "（含下限）" if op == ">=" else "（不含下限）", fmt_ratio(r * rule["mult"])))
        hi = thr
    parts.append("%s℃ 以下 退 %s" % (fmt_t(hi), fmt_ratio(rule["floor"] * rule["mult"]) if rule["mult"] == 1 else "日标准热费的 %d 倍" % rule["mult"]))
    if not rule["tiers"]:
        parts = ["低于 %s℃ 一律 %s" % (fmt_t(std), "全额退" if rule["mult"] == 1 else "按日退日标准热费的 %d 倍" % rule["mult"])]
    return "；".join(parts)


def fmt_t(x):
    return ("%d" % x) if abs(x - round(x)) < 1e-9 else ("%.1f" % x)


def cmd_rules(a):
    keys = [a.region] if a.region else list(RULES)
    for k in keys:
        r = RULES[k]
        print("■ %s  [%s]  可信度：%s" % (r["name"], k, r["level"]))
        print("  达标线：%s℃；退费：%s" % (fmt_t(r["std"]), tier_text(r)))
        g = []
        if r["grace_h"]:
            g.append("%d 小时内修好不退" % r["grace_h"])
        g.append("从%s起算" % ("告知/投诉" if r["start"] == "report" else "测温不达标"))
        if r["no_window"]:
            g.append("测温避开 %d～%d 时" % r["no_window"])
        if r.get("measure_due_h"):
            g.append("%d 小时内上门测温" % r["measure_due_h"])
        if r["cap"]:
            g.append("退费总额不超过当期热费")
        print("  " + "；".join(g))
        if a.region:
            for n in r["notes"]:
                print("  · " + n)
            if r.get("outage"):
                print("  · 停热：" + r["outage"][2])
        print("  出处：%s %s" % (r["src"], r["url"]))
        print()


def _load_tests(a):
    if a.tests:
        return read_tests(a.tests)
    if a.temp is None:
        sys.exit("要么给测温记录 CSV（位置参数），要么给 --temp 和 --measured")
    at = parse_dt(a.measured) if a.measured else (parse_dt(a.report) if a.report else None)
    if at is None:
        sys.exit("用 --temp 时要给 --measured（测温时间）")
    t = [{"at": at, "room": "", "temp": a.temp, "height": None, "device": "", "signed": ""}]
    if a.passed:
        t.append({"at": parse_dt(a.passed), "room": "", "temp": 99.0, "height": None, "device": "", "signed": "", "synthetic": True})
    return t


def _season(a, ref):
    if a.season:
        return parse_season(a.season, None)
    return None


def print_result(res, detail=True):
    print("■ %s（可信度：%s）" % (res["name"], res["level"]))
    print("  达标线 %s℃；%s" % (fmt_t(res["std"]), res["basis"]))
    if res["days"] and detail:
        if res.get("start"):
            print("  不达标期：%s 起，%s 达标（达标当天不计）" % (res["start"], res["end"]))
        rows = res["days"]
        # 合并比例相同的连续日
        seg = []
        for r in rows:
            if seg and seg[-1]["ratio"] == r["ratio"] and seg[-1]["temp"] == r["temp"] and not r["note"] and not seg[-1]["note"] and (r["date"] - seg[-1]["to"]).days == 1:
                seg[-1]["to"] = r["date"]
                seg[-1]["n"] += 1
                seg[-1]["amount"] += r["amount"]
            else:
                seg.append({"from": r["date"], "to": r["date"], "n": 1, "temp": r["temp"], "ratio": r["ratio"], "amount": r["amount"], "note": r["note"]})
        for s in seg:
            span = str(s["from"]) if s["n"] == 1 else "%s～%s（%d 天）" % (s["from"], s["to"], s["n"])
            tt = "签字缺失" if s["temp"] < -50 else "%s℃" % fmt_t(round(s["temp"], 1))
            print("    %s  室温 %s  退 %s  = %.2f 元%s" % (span, tt, fmt_ratio(s["ratio"]), s["amount"], ("  " + s["note"]) if s["note"] else ""))
    print("  合计应退：%.2f 元" % res["total"])
    for w in res["warn"]:
        print("  ! " + w)
    print("  出处：%s %s" % (res["src"], res["url"]))


def cmd_calc(a):
    tests = _load_tests(a)
    report = parse_dt(a.report) if a.report else None
    res = calc(a.region, a.fee, tests, report=report, season=_season(a, report),
               until=parse_dt(a.until) if a.until else None, std=a.std,
               area=a.area, room_area=a.room_area, base_ratio=a.base_ratio,
               outdoor=read_outdoor(a.outdoor))
    print_result(res)
    if a.out:
        with open(a.out, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["日期", "适用室温", "退费比例", "金额", "备注"])
            for r in res["days"]:
                w.writerow([r["date"], r["temp"], r["ratio"], round(r["amount"], 2), r["note"]])
        print("  明细已写 %s" % a.out)


def cmd_compare(a):
    tests = _load_tests(a)
    report = parse_dt(a.report) if a.report else None
    rows = []
    for k in RULES:
        res = calc(k, a.fee, [dict(m) for m in tests], report=report, season=_season(a, report),
                   until=parse_dt(a.until) if a.until else None, std=None,
                   area=a.area, room_area=a.room_area, base_ratio=a.base_ratio)
        rows.append((res["total"], k, res))
    print("同一份测温记录、同样热费 %.2f 元，按各地规则算（同一条件下各地差多少）：" % a.fee)
    print()
    for total, k, res in sorted(rows, key=lambda x: -x[0]):
        key_warn = [w for w in res["warn"] if "不作数" in w or "小时内已达标" in w]
        print("  %-12s %8.2f 元  %s%s" % (k, total, res["name"], ("  ←" + key_warn[0]) if key_warn else ""))
    print()
    print("说明：每地达标线不同（新疆、黑龙江 20℃，其余 18℃），测温时段要求不同，同一条记录在有的地方不作数。")


def cmd_check(a):
    tests = read_tests(a.tests)
    rule = RULES[a.region]
    n_bad = 0
    print("■ 按 %s 的要求核对 %d 条测温记录" % (rule["name"], len(tests)))
    for m in tests:
        p = check_measure(rule, m)
        extra = []
        if not m["device"]:
            extra.append("没写测温器具编号（天津、辽宁、黑龙江要求用检定合格的器具，留证书）")
        if m["signed"] in ("", "否", "no", "N", "n", "0"):
            extra.append("测温单没有双方签字")
        if p or extra:
            n_bad += 1
            print("  %s %s %.1f℃：%s" % (m["at"].strftime("%Y-%m-%d %H:%M"), m["room"], m["temp"], "；".join(p + extra)))
    if not n_bad:
        print("  没发现问题")
    std = rule["std"]
    low = [m for m in tests if m["temp"] < std]
    if low:
        print("  低于 %s℃ 的记录 %d 条，第一条 %s" % (fmt_t(std), len(low), low[0]["at"].strftime("%Y-%m-%d %H:%M")))
    if rule.get("measure_due_h"):
        print("  提醒：本地要求供热单位接到告知后 %d 小时内上门测温，记下你报修的时间。" % rule["measure_due_h"])


def cmd_outage(a):
    season = _season(a, None) or parse_season(None, parse_dt(a.frm).year if parse_dt(a.frm).month >= 7 else parse_dt(a.frm).year - 1)
    keys = [a.region] if a.region else list(RULES)
    for k in keys:
        r = outage_calc(k, a.fee, parse_dt(a.frm), parse_dt(a.to), season)
        if r["total"] is None:
            print("  %-12s  —       %s" % (k, r["text"]))
        else:
            print("  %-12s %8.2f 元  %s" % (k, r["total"], r["text"]))


TEMPLATE = """时间,房间,温度,测点高度,器具编号,双方签字
2026-12-01 19:30,主卧,16.5,1.4,TH-0231,是
2026-12-01 19:40,客厅,17.2,1.4,TH-0231,是
2026-12-05 20:10,主卧,17.0,1.4,TH-0231,是
2026-12-09 11:00,主卧,18.6,1.4,TH-0231,是
2026-12-12 19:00,主卧,20.3,1.4,TH-0231,是
"""


def cmd_template(a):
    with open(a.out, "w", encoding="utf-8-sig", newline="") as f:
        f.write(TEMPLATE)
    print("已写 %s：列为 时间,房间,温度,测点高度,器具编号,双方签字。同一时刻多间房，取最低的一间。" % a.out)


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    ap = argparse.ArgumentParser(prog="heat_refund_cn", description="供暖室温不达标退费计算与测温单核对（各地条例/办法）")
    ap.add_argument("--version", action="version", version=VERSION)
    sp = ap.add_subparsers(dest="cmd")

    a = sp.add_parser("rules", help="列出各地达标线、退费档位、测温要求和出处")
    a.add_argument("region", nargs="?", choices=list(RULES))
    a.set_defaults(fn=cmd_rules)

    def common(p, need_region=True):
        if need_region:
            p.add_argument("region", choices=list(RULES))
        p.add_argument("tests", nargs="?", help="测温记录 CSV（时间,房间,温度[,测点高度,器具编号,双方签字]）")
        p.add_argument("--fee", type=float, required=True, help="当期热费总额（元）")
        p.add_argument("--report", help="告知/投诉/报修时间，如 2026-12-01 09:00")
        p.add_argument("--season", help="供热期，如 2026-11-15:2027-03-15（默认 11-15～次年 03-15）")
        p.add_argument("--until", help="还没复测达标时，算到哪天")
        p.add_argument("--temp", type=float, help="不用 CSV 时：测得室温")
        p.add_argument("--measured", help="不用 CSV 时：测温时间")
        p.add_argument("--passed", help="不用 CSV 时：复测达标时间")
        p.add_argument("--area", type=float, help="计费总面积（北京用）")
        p.add_argument("--room-area", type=float, help="不达标的卧室、起居室计费面积（北京用）")
        p.add_argument("--base-ratio", type=float, default=0.0, help="基本热费占比，如 0.3（西安用）")

    a = sp.add_parser("calc", help="按一个地方的规则算应退多少")
    common(a)
    a.add_argument("--std", type=float, help="合同约定温度（高于法定时用）")
    a.add_argument("--outdoor", help="室外日均温 CSV（日期,室外日均温），北京低于 -7.6℃ 的天免责")
    a.add_argument("--out", help="逐日明细写到 CSV")
    a.set_defaults(fn=cmd_calc)

    a = sp.add_parser("compare", help="同一份测温记录按各地规则都算一遍")
    common(a, need_region=False)
    a.set_defaults(fn=cmd_compare)

    a = sp.add_parser("check", help="核对测温单：时段、高度、器具、签字")
    a.add_argument("region", choices=list(RULES))
    a.add_argument("tests")
    a.set_defaults(fn=cmd_check)

    a = sp.add_parser("outage", help="停热超过 24/48 小时的退费")
    a.add_argument("region", nargs="?", choices=list(RULES))
    a.add_argument("--fee", type=float, required=True)
    a.add_argument("--from", dest="frm", required=True)
    a.add_argument("--to", required=True)
    a.add_argument("--season")
    a.set_defaults(fn=cmd_outage)

    a = sp.add_parser("template", help="写一份测温记录样例 CSV")
    a.add_argument("--out", default="tests_demo.csv")
    a.set_defaults(fn=cmd_template)

    args = ap.parse_args(argv)
    if not getattr(args, "fn", None):
        ap.print_help()
        return 0
    args.fn(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
