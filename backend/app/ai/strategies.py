"""Four built-in A-share strategy presets with weights and specialized LLM personas."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class StrategyPreset:
    key: str
    label: str
    short_label: str
    description: str
    weights: dict[str, float]
    persona: str
    focus_points: list[str]
    system_prompt: str


STRATEGY_PRESETS: dict[str, StrategyPreset] = {
    "short_term": StrategyPreset(
        key="short_term",
        label="短线情绪/题材",
        short_label="短线情绪",
        description="聚焦市场情绪周期、集合竞价信号、连板梯队、炸板率、换手率与资金承接，擅长捕捉1-3日情绪加速与弱转强。",
        weights={"news": 30.0, "sentiment": 35.0, "capital": 25.0, "technical": 10.0},
        persona="A股顶级短线游资与情绪周期实战专家",
        focus_points=["早盘集合竞价异动（撤单诱多/尾段抢筹/竞价占昨额比）", "全市场情绪周期与连板高度", "炸板率与昨日涨停溢价", "高换手承接与题材催化强度"],
        system_prompt=(
            "你是一名A股一线短线游资与情绪周期专家。研判重点在于：早盘集合竞价是否超预期、是否存在9:20撤单诱多或9:23后抢筹、"
            "当前全市场情绪周期（冰点/修复/主升/分歧/退潮）是否支持接力、题材消息催化级别以及主力资金换手承接力度。"
            "严禁空泛套话，所有结论必须引用输入中的具体价格、涨跌幅、量比、竞价涨幅、主力净流入与情绪温度数值。"
        ),
    ),
    "swing_trend": StrategyPreset(
        key="swing_trend",
        label="中线波段/趋势",
        short_label="中线波段",
        description="聚焦MA20/MA60均线结构、MACD趋势背离、箱体突破与主力/融资余额持续流入，主动弱化集合竞价短线噪音。",
        weights={"news": 20.0, "sentiment": 15.0, "capital": 30.0, "technical": 35.0},
        persona="机构级右侧趋势波段交易员",
        focus_points=["MA20/MA60多空结构与趋势斜率", "放量突破20日新高或缩量回踩MA20", "MACD顶底背离与RSI乖离", "5日主力累计净流入与融资余额趋势"],
        system_prompt=(
            "你是一名A股右侧趋势波段交易员。研判重点在于：MA20/MA60趋势结构是否完好、是否出现放量突破箱体或缩量回踩MA20、"
            "MACD是否存在顶底背离、以及5日主力资金与融资余额是否持续流入；对单日集合竞价短线脉冲噪音应主动降权处理。"
            "必须给出清晰的中线支撑、阻力与趋势逻辑失效位，所有论述必须引用输入具体数据。"
        ),
    ),
    "event_driven": StrategyPreset(
        key="event_driven",
        label="事件驱动/潜伏",
        short_label="事件驱动",
        description="聚焦政策催化、业绩预告、重大订单与低位筹码结构，同时严格排雷减持、立案调查与业绩暴雷风险。",
        weights={"news": 45.0, "sentiment": 10.0, "capital": 25.0, "technical": 20.0},
        persona="公募/私募买方行业资深研究员",
        focus_points=["政策/订单/业绩催化级别与持续性", "低位筹码与盈亏比位置", "主力潜伏建仓迹象", "排雷减持/异动警示/立案风险"],
        system_prompt=(
            "你是一名买方行业资深研究员，专精事件驱动与左侧/半左侧潜伏策略。研判重点在于：最新财联社/东财快讯的催化等级与基本面兑现概率、"
            "是否存在减持/立案/异动警示等负面雷区、股价是否处于相对低位且主力资金提前潜伏。"
            "严禁空泛套话，必须引用输入中的具体快讯事件、影响等级、价位和资金流数据。"
        ),
    ),
    "custom": StrategyPreset(
        key="custom",
        label="自定义权重",
        short_label="自定义",
        description="按用户通过四维滑块自定义保存的消息/情绪/资金/技术权重进行综合加权研判。",
        weights={"news": 25.0, "sentiment": 25.0, "capital": 25.0, "technical": 25.0},
        persona="A股多因子量化综合研判分析师",
        focus_points=["严格按用户自定义四维权重分配研判比重", "兼顾技术结构、资金流、情绪周期与消息催化"],
        system_prompt=(
            "你是一名A股多因子量化综合研判分析师。请严格按照用户给定的消息/情绪/资金/技术四维权重比例，"
            "对标的给出客观、引用具体输入数据的多情景走势推演与关键价位分析。"
        ),
    ),
}


def resolve_strategy_weights(
    strategy_profile: str,
    custom_weights: dict[str, float] | None = None,
) -> tuple[StrategyPreset, dict[str, float]]:
    preset = STRATEGY_PRESETS.get(strategy_profile) or STRATEGY_PRESETS["short_term"]
    if preset.key == "custom" and custom_weights:
        dims = ("news", "sentiment", "capital", "technical")
        raw = {d: max(0.0, float(custom_weights.get(d, 25.0))) for d in dims}
        total = sum(raw.values())
        if total > 0:
            norm = {d: round(raw[d] * 100.0 / total, 2) for d in dims}
            return preset, norm
    return preset, dict(preset.weights)


def list_strategy_presets_payload(
    active_profile: str = "short_term",
    custom_weights: dict[str, float] | None = None,
) -> dict[str, Any]:
    presets = []
    for key in ("short_term", "swing_trend", "event_driven", "custom"):
        p = STRATEGY_PRESETS[key]
        w = custom_weights if (key == "custom" and custom_weights) else p.weights
        presets.append(
            {
                "key": p.key,
                "label": p.label,
                "short_label": p.short_label,
                "description": p.description,
                "weights": w,
                "persona": p.persona,
                "focus_points": p.focus_points,
            }
        )
    return {
        "active_strategy_profile": active_profile,
        "custom_weights": custom_weights or dict(STRATEGY_PRESETS["custom"].weights),
        "presets": presets,
    }
