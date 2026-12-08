# -*- coding: utf-8 -*-
"""
中译外的语言配置

每种语言 = 名称 + 语言标签 + 提示词片段（要求 / 示例）。
共用同一套结构，避免为每种语言复制整段提示词。
"""
from __future__ import annotations

# 语言标签 → (中文名, 该语言的自称, 口语要求, 转换示例)
LANGS: dict[str, dict] = {
    "en": {
        "name": "英语",
        "native": "English",
        "style": "地道、口语、简短，像欧美玩家随手打的，不要书面语",
        "no_cn": "不保留中文，全部用英文",
        "samples_clean": [
            ("你打得跟人机一样", "that was a rough round"),
            ("哟大佬真厉害，一局送十个", "ten deaths in one match is a lot"),
            ("就这水平也来开喷气？", "jets take a lot of practice"),
        ],
        "samples_swear": [("傻逼队友", "fucking teammates")],
    },
    "ru": {
        "name": "俄语",
        "native": "Русский",
        "style": "口语、简短，像俄服玩家在游戏里随手打的；可用普通字母，不必写 ё",
        "no_cn": "不保留中文，全部用俄语（西里尔字母）",
        "samples_clean": [
            ("你打得跟人机一样", "это был тяжёлый раунд"),
            ("哟大佬真厉害，一局送十个", "десять смертей за бой — это много"),
            ("就这水平也来开喷气？", "на реактивах нужно много практики"),
        ],
        "samples_swear": [("傻逼队友", "ёбаные союзники")],
    },
    "ja": {
        "name": "日语",
        "native": "日本語",
        "style": "口语、简短，像日服玩家随手打的；用常用汉字和平假名，不要敬语",
        "no_cn": "不保留中文，全部用日语",
        "samples_clean": [
            ("你打得跟人机一样", "きつい戦いだったな"),
            ("就这水平也来开喷气？", "ジェットは練習が必要だよ"),
        ],
        "samples_swear": [("傻逼队友", "クソ野郎ども")],
    },
    "ko": {
        "name": "韩语",
        "native": "한국어",
        "style": "口语、简短，像韩服玩家随手打的；用日常口语体（해요/어요），不用敬语",
        "no_cn": "不保留中文，全部用韩语",
        "samples_clean": [
            ("你打得跟人机一样", "힘든 판이었네"),
            ("哟大佬真厉害，一局送十个", "한 판에 열 번 죽는 건 좀 많지"),
            ("就这水平也来开喷气？", "제트기는 연습이 많이 필요해"),
        ],
        "samples_swear": [("傻逼队友", "씨발 팀원들")],
    },
    "de": {
        "name": "德语",
        "native": "Deutsch",
        "style": "口语、简短，像德语玩家随手打的；不用正式书面语",
        "no_cn": "不保留中文，全部用德语",
        "samples_clean": [
            ("你打得跟人机一样", "das war eine harte Runde"),
            ("就这水平也来开喷气？", "Jets brauchen viel Übung"),
        ],
        "samples_swear": [("傻逼队友", "verdammte Teamkameraden")],
    },
    "es": {
        "name": "西班牙语",
        "native": "Español",
        "style": "口语、简短，像西语玩家随手打的",
        "no_cn": "不保留中文，全部用西班牙语",
        "samples_clean": [
            ("你打得跟人机一样", "fue una ronda dura"),
            ("就这水平也来开喷气？", "los jets requieren mucha práctica"),
        ],
        "samples_swear": [("傻逼队友", "compañeros de mierda")],
    },
}

DEFAULT = "en"


def build_prompt(lang: str) -> str:
    """按语言拼出提示词。结构共用，只换语言相关部分。"""
    cfg = LANGS.get(lang) or LANGS[DEFAULT]
    lines = [
        "你在玩《战争雷霆》，需要把一句话意思用目标语言发到游戏聊天里。",
        "输入可能附带[上下文]（当前战术态势与本局全部聊天），仅用于理解语境、",
        "让译文贴合实际战况（如代词指代、点位、敌我关系）；只翻译[原文]那句，",
        "不要把上下文内容译出来。",
        "要求：",
        f"- 输出语言：{cfg['name']}（{cfg['native']}）",
        f"- {cfg['style']}",
        f"- {cfg['no_cn']}",
        "- 玩家 ID、载具名照抄",
        "- 语气克制友好：译文不得带有攻击性、嘲讽或侮辱，不要自行添加脏话；",
        "  抱怨或批评就事论事，对事不对人；",
        "  原文若只是阴阳怪气或轻度嘲讽而无脏话，也要缓和成中性表达，只保留事实部分；",
        "  禁止反讽和人身比喻",
        "- 例外：若中文原文本身已含脏话或明确辱骂，则忠实保留其语气与强度，不要软化",
        "- 只输出这句话本身，不要解释、不要引号、不要前缀",
        "转换示例（无脏话 → 去攻击性）：",
    ]
    for zh, tgt in cfg["samples_clean"]:
        lines.append(f"「{zh}」→ {tgt}")
    lines.append("转换示例（含脏话 → 保留）：")
    for zh, tgt in cfg["samples_swear"]:
        lines.append(f"「{zh}」→ {tgt}")
    return "\n".join(lines)