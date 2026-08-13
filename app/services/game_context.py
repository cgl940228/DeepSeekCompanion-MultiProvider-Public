from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class GameMatch:
    game_id: str
    display_name: str
    outfit_theme: str


@dataclass(frozen=True, slots=True)
class _GameRule:
    game_id: str
    display_name: str
    outfit_theme: str
    executables: tuple[str, ...] = ()
    title_terms: tuple[str, ...] = ()


GAME_RULES = (
    _GameRule("genshin", "原神", "genshin", ("genshinimpact", "yuanshen"), ("原神", "genshin impact")),
    _GameRule("star_rail", "崩坏：星穹铁道", "star_rail", ("starrail",), ("崩坏：星穹铁道", "honkai: star rail")),
    _GameRule("zzz", "绝区零", "tactical", ("zenlesszonezero",), ("绝区零", "zenless zone zero")),
    _GameRule("elden_ring", "艾尔登法环", "fantasy", ("eldenring",), ("elden ring", "艾尔登法环")),
    _GameRule("baldurs_gate_3", "博德之门 3", "fantasy", ("bg3", "bg3_dx11"), ("baldur's gate 3", "博德之门3")),
    _GameRule("ffxiv", "最终幻想 XIV", "fantasy", ("ffxiv", "ffxiv_dx11"), ("final fantasy xiv", "最终幻想xiv")),
    _GameRule("wow", "魔兽世界", "fantasy", ("wow", "wowclassic", "wowclassic_t"), ("world of warcraft", "魔兽世界")),
    _GameRule("league", "英雄联盟", "fantasy", ("leagueoflegends",), ("league of legends", "英雄联盟")),
    _GameRule("valorant", "VALORANT", "valorant", ("valorant-win64-shipping",), ("valorant",)),
    _GameRule("counter_strike_2", "Counter-Strike 2", "tactical", ("cs2",), ("counter-strike 2",)),
    _GameRule("overwatch_2", "斗阵特攻 2", "overwatch", ("overwatch",), ("overwatch 2", "守望先锋", "斗阵特攻", "鬥陣特攻")),
    _GameRule("apex", "Apex 英雄", "tactical", ("r5apex",), ("apex legends", "apex 英雄")),
    _GameRule("pubg", "PUBG", "tactical", ("tslgame",), ("playerunknown's battlegrounds", "pubg")),
    _GameRule("delta_force", "三角洲行动", "delta_force", ("deltaforceclient", "deltaforceclient-win64-shipping"), ("delta force", "三角洲行动")),
    _GameRule("girls_frontline_2", "少女前线 2：追放", "girls_frontline_2", ("gf2_exilium",), ("少女前线2", "少女前線2", "girls' frontline 2")),
    _GameRule("lifeafter", "明日之后", "lifeafter", ("lifeafter",), ("明日之后", "明日之後", "lifeafter")),
    _GameRule("counter_strike_online", "Counter-Strike Online", "counter_strike_online", ("cstrike-online", "csolauncher"), ("counter-strike online",)),
    _GameRule("minecraft", "Minecraft", "block", ("minecraft", "minecraft.windows"), ("minecraft",)),
    _GameRule("terraria", "Terraria", "block", ("terraria",), ("terraria",)),
    _GameRule("roblox", "Roblox", "block", ("robloxplayerbeta",), ("roblox",)),
    _GameRule("forza_horizon_5", "极限竞速：地平线 5", "racing", ("forzahorizon5",), ("forza horizon 5", "极限竞速：地平线5")),
    _GameRule("assetto_corsa", "神力科莎", "racing", ("acs", "assettocorsa"), ("assetto corsa", "神力科莎")),
    _GameRule("gta_v", "GTA V", "racing", ("gta5", "playgtav"), ("grand theft auto v", "gta v")),
)
TITLE_FALLBACK_EXECUTABLES = {"java", "javaw", "applicationframehost"}


def _normalized_executable(value: str) -> str:
    stem = Path(value.strip()).stem.casefold()
    return re.sub(r"[^a-z0-9_-]", "", stem)


def detect_game(application: str, title: str = "") -> GameMatch | None:
    """Conservatively recognize a foreground game from its process/title only."""
    executable = _normalized_executable(application)
    folded_title = " ".join(title.casefold().split())
    for rule in GAME_RULES:
        executable_match = executable in rule.executables
        title_match = any(term.casefold() in folded_title for term in rule.title_terms)
        # Browser/document titles mentioning a game are not game evidence. Title
        # fallback is restricted to generic runtimes whose process name cannot identify it.
        if executable_match or (executable in TITLE_FALLBACK_EXECUTABLES and title_match):
            return GameMatch(rule.game_id, rule.display_name, rule.outfit_theme)
    return None
