"""返回字典的接口长什么样：只用来生成前端类型和在测试里核对，运行时不过滤、不改写返回内容。

- 接口上写 `responses=doc(模型)`，模型就进 OpenAPI，由 scripts/gen_api_types.py 生成到前端；
- tests/conftest.py 用这些模型核对测试里每一次成功的返回：多一列、少一列、类型不对都会失败；
- NotRequired 表示这个键可能不出现，`| None` 表示会出现但可能没有值，两者不要混用。
"""

from __future__ import annotations

from typing import Any, Literal, NotRequired, TypedDict

from pydantic import ConfigDict

from workbench.datasets.store import DatasetInfo
from workbench.workspace import MktConfig


def doc(model: Any) -> dict[int | str, dict[str, Any]]:
    return {200: {"model": model}}


class Base(TypedDict):
    __pydantic_config__ = ConfigDict(extra="forbid")  # type: ignore[misc]


Cell = str | float | None


class Ok(Base):
    ok: bool


# ================================================================ 财务筛选、个股
class Frame(Base):
    columns: list[str]
    rows: list[list[Cell]]


FinView = Literal["low", "real", "narrative", "quarterly", "pbroe", "chip"]


class ViewPayload(Frame):
    view: FinView
    years: NotRequired[list[float]]
    latest: NotRequired[str | None]
    funnel: NotRequired[Frame]


class IndustryPayload(Base):
    e3_year: int | None
    summary: Frame
    chip: Frame | None


class ReportItem(Base):
    name: str
    kind: Literal["stock", "chain"]
    title: str
    code: str | None
    modified: str


class ReportList(Base):
    reports: list[ReportItem]


class ExportItem(Base):
    name: str
    size: int
    modified: str


class ExportList(Base):
    files: list[ExportItem]


class ParamItem(Base):
    group: str
    key: str
    name: str
    note: str
    kind: Literal["number", "bool", "text"]
    value: str | float
    default: str | float


class BizItem(Base):
    code: str
    name: str
    model: str


class FinParams(Base):
    path: str
    models: list[str]
    items: list[ParamItem]
    biz: list[BizItem]


class FinDates(Base):
    行情快照日: NotRequired[str | None]
    一致预期日期: NotRequired[str | None]
    财务最新报告期: NotRequired[str | None]
    财务最新报告期覆盖家数: NotRequired[int | None]


class FinMetaPbroe(Base):
    最近建档调仓日: NotRequired[str | None]
    最近调仓日: NotRequired[str | None]
    本期变动: NotRequired[str | None]
    相对上期: NotRequired[str | None]
    实时监测快照: NotRequired[str | None]
    分组规则: NotRequired[str | None]
    调仓月份: NotRequired[list[int]]
    错误: NotRequired[str | None]
    参数: NotRequired[dict[str, Any]]


class FinMetaChip(Base):
    截至: NotRequired[str | None]
    参数: NotRequired[dict[str, float]]


FinMetaBody = TypedDict("FinMetaBody", {
    "schema_version": int,
    "tables": dict[str, int],
    "generated_at": str,
    "host": NotRequired[str],
    "workbook": NotRequired[str | None],
    "notes": NotRequired[list[str]],
    "一致预期折扣": NotRequired[float | None],
    "首期折现年数": NotRequired[float | None],
    "数据日期": FinDates,
    "基准年": int,
    "E1~E3年份": list[int],
    "PB-ROE": NotRequired[FinMetaPbroe],
    "筹码": NotRequired[FinMetaChip | None],
    "参数": dict[str, str | float],
})


class FinMeta(Base):
    meta: FinMetaBody
    version: str | None
    imported_at: str | None
    quality: str | None
    warnings: list[str]


class QuantBrief(Base):
    id: str
    name: str
    data_date: str
    kind: Literal["调仓", "月度提示"]


class QuantList(Base):
    strategies: list[QuantBrief]


class QuantStep(Base):
    step: str
    count: float


class QuantParam(Base):
    key: str
    label: str
    value: str | float


class QuantColumn(Base):
    key: str
    label: str
    fmt: Literal["text", "yi", "x", "x1", "pct", "spct", "int", "flag", "date", "pp"]
    tip: str


class QuantStability(Base):
    """把一个参数改一下重新选：入选几只，其中几只和原名单相同。"""

    参数: str
    原值: str | float
    改为: str | float
    入选: float
    相同: float


class QuantChange(Base):
    """如果现在调仓会换谁；正式调仓的名单里是这次实际换了谁。"""

    code: str
    name: str
    动作: Literal["调出", "调入"]
    原因: str


class QuantStrategy(QuantBrief):
    summary: str
    generated_at: str
    report_period: str
    previous_rebalance: str | None
    rebalance_rule: str
    next_rebalance: str
    reminder: str
    changes: list[QuantChange]
    funnel: list[QuantStep]
    params: list[QuantParam]
    columns: list[QuantColumn]
    stability: list[QuantStability]
    notes: list[str]
    sources: list[str]
    table: Frame
    imported_at: str | None
    warnings: list[str]


class Security(Base):
    code: str
    name: str
    market: Literal["A", "HK"]
    company_id: str
    sw_l1: NotRequired[str | None]
    a_code: NotRequired[str | None]
    hk_code: NotRequired[str | None]
    py: NotRequired[str | None]
    py_full: NotRequired[str | None]


class PivotItem(Base):
    item: str
    pct: bool
    values: list[float | None]


class Pivot(Base):
    periods: list[str]
    items: list[PivotItem]


class ScreenHit(Base):
    view: FinView
    label: str
    detail: str


class StockChip(Base):
    main: dict[str, Cell]
    series: Frame | None
    holders: Frame | None


StockMeta = TypedDict("StockMeta", {
    "generated_at": str,
    "数据日期": FinDates,
    "基准年": int,
    "E1~E3年份": list[int],
})


class PriceBreak(Base):
    date: str
    prev_date: str
    change: float


class LiveValuation(Base):
    """A 股估值按最新收盘联动；ratio 为空表示疑似除权又确认不了股本，数字沿用快照。"""

    a_code: str
    date: str
    close: float
    snap_date: str
    snap_close: float
    snap_close_date: str
    ratio: float | None
    price_ratio: float
    share_ratio: float | None
    fallback: bool
    ex_rights: list[PriceBreak]
    same_day: bool
    market_cap: float | None
    PB: float | None
    动态PE: float | None
    预测股息率: float | None
    process: str
    notes: list[str]


class StockPayload(Base):
    security: Security
    meta: StockMeta
    main: dict[str, Cell] | None
    quarterly: dict[str, Cell] | None
    hits: list[ScreenHit]
    pbroe: Frame
    realisation: Frame
    annual: Pivot
    quarters: Pivot
    chip: StockChip | None
    live: LiveValuation | None


class WindowStat(Base):
    freq: Literal["M", "Q"]
    points: int
    start: str | None
    end: str | None
    current: float | None
    percentile: float | None
    min: float | None
    max: float | None
    median: float | None
    note: NotRequired[str]


Windows = TypedDict("Windows", {"5y": WindowStat, "all": WindowStat})


class ValuationOk(Base):
    ok: Literal[True]
    code: str
    freq: Literal["M", "Q"]
    source: str
    series: list[tuple[str, float]]
    windows: Windows
    current_date: str | None


class ValuationNone(Base):
    ok: Literal[False]
    reason: str
    current_date: NotRequired[str | None]


class AppHit(Base):
    id: str
    label: str
    path: str
    py: str


class DatasetHit(Base):
    id: str
    label: str


class ResearchHit(Base):
    company: str
    code: str | None
    vault: str
    industry: str
    rating: str


class DocCompanyRef(Base):
    code: str
    name: str


class DocHit(Base):
    id: str
    title: str
    type: str
    company_name: str
    company_code: str
    companies: list[DocCompanyRef]
    industry: str
    date: str
    missing: bool


class SearchResult(Base):
    stocks: list[Security]
    apps: list[AppHit]
    datasets: list[DatasetHit]
    research: list[ResearchHit]
    docs: list[DocHit]


# ================================================================ 行情与股票池
class FxInfo(Base):
    pair: str
    rate: float
    date: str
    kind: Literal["中间价", "即期"]
    source: str


class QuoteValuation(Base):
    code: str
    date: str
    price: float | None
    prev_close: float | None
    pe_ttm: float | None
    pb_mrq: float | None
    mcap: float | None
    currency: str
    source: str
    primary: bool
    intraday: bool
    fetched_at: str
    note: str


class AhPremium(Base):
    a_price: float
    a_date: str
    h_date: str | None
    h_price_cny: float
    premium: float
    process: str


class HkBlock(Base):
    ok: bool
    price_ccy: str
    warnings: list[str]
    fx: FxInfo | None
    reason: NotRequired[str]
    a_code: NotRequired[str]
    e1: NotRequired[float]
    e1_year: NotRequired[int | str]
    shares: NotRequired[float]
    eps_cny: NotRequired[float]
    eps_hkd: NotRequired[float | None]
    pe_e1: NotRequired[float | None]
    process: NotRequired[str]
    ah: NotRequired[AhPremium]


class LastBar(Base):
    date: str
    close: float
    prev_close: float | None
    change: float | None
    source: str


class CorpEvent(Base):
    date: str
    text: str
    factor: float


class FetchState(Base):
    version: str | None
    created_at: str | None
    failed: str | None
    in_universe: bool


class QuotePayload(Base):
    """bars 每行：日期、开、高、低、收、成交量、来源。
    corp_actions 是已查明的除权；ex_rights 是除权数据解释不了的疑似除权日。"""

    code: str
    currency: str
    bars: list[tuple[str, float | None, float | None, float | None, float, float | None, str]]
    last: LastBar | None
    valuation: QuoteValuation | None
    fx: dict[str, FxInfo] | None
    hk: HkBlock | None
    corp_actions: list[CorpEvent]
    ex_rights: list[PriceBreak]
    fetched: FetchState
    watched: bool
    watch_group: str


class MktStatusRow(Base):
    code: str
    pools: list[str]
    group: str
    date: str | None
    close: float | None
    source: str | None
    pe_ttm: float | None
    pb_mrq: float | None
    val_primary: bool | None
    val_date: str | None


class MktDatasetState(Base):
    version: str
    created_at: str
    data_date: str | None
    rows: int | None
    summary: str
    failed: dict[str, str] | list[str] | None
    gaps: dict[str, list[tuple[str, str]]]
    targets: dict[str, str] | None
    note: str | None


class XcheckRow(Base):
    date: str
    code: str
    field: str
    main: float
    main_source: str
    other: float
    other_source: str
    diff: float
    ok: bool


class XcheckVerdict(Base):
    date: str
    level: Literal["ok", "warn", "stop", "none"]
    codes: int
    bad: list[XcheckRow]
    text: str


class MktStatus(Base):
    rows: list[MktStatusRow]
    datasets: dict[str, MktDatasetState | None]
    fx: dict[str, FxInfo]
    xcheck: XcheckVerdict | None
    settings: MktConfig


class PoolRow(Base):
    code: str
    name: str
    market: Literal["A", "HK"]
    watchlist: bool
    coverage: bool
    coverage_level: str
    group: str


class PoolPayload(Base):
    rows: list[PoolRow]
    file: str


class TrackRow(Base):
    """change 为空时（疑似除权或缺数据）原因在 change_note；stale：没有更新到应有的交易日。"""

    code: str
    name: str
    currency: str | None
    date: str | None
    close: float | None
    change: float | None
    change_note: str
    stale: bool
    pe_ttm: float | None
    pb_mrq: float | None
    val_date: str | None
    val_primary: bool | None


class TrackPayload(Base):
    group: str
    rows: list[TrackRow]


class WatchAdded(Base):
    added: list[str]
    kept: list[str]


class WatchState(Base):
    code: str
    watched: bool
    group: str


# ================================================================ 研究知识库
class KbVault(Base):
    lib: str
    root: str
    folders: int
    profiles: int
    marginals: int
    error: str | None


class KbSettingsBrief(Base):
    stale_days: int
    pending_levels: list[str]
    exclude: list[str]


class KbMetaBrief(Base):
    scanned_at: str
    today: str
    companies: int
    changes: int
    catalysts: int
    overdue: int
    pending_companies: int
    pending_items: int
    settings: KbSettingsBrief
    vaults: list[KbVault]


class FinCross(Base):
    hits: list[ScreenHit]
    beat: str
    beat_ratio: float | None
    beat_period: str | None
    pb: float | None
    pbroe_pb_pct: float | None


class PriceInfo(Base):
    """现价与空间。target_adj 是折算到现价口径的目标价，没有除权时等于 target_mid，折算不了为空。"""

    price: float | None
    price_currency: str | None
    price_date: str | None
    price_source: str | None
    upside: float | None
    upside_note: str
    target_adj: float | None
    target_factor: float
    target_blocked: bool


class RatingBase(Base):
    vault: str
    folder: str
    company: str
    code: str | None
    company_id: str | None
    matched: bool
    industry: str
    coverage_level: str
    rating: str
    rating_raw: str
    rating_legacy: str
    target_raw: str
    target_mid: float | None
    target_is_range: bool
    currency: str
    currency_inferred: bool
    rating_date: str
    last_updated: str
    days_since_update: int | None
    evidence_status: str
    latest_change_date: str
    latest_change_direction: str
    latest_change_direction_raw: str
    latest_change_title: str
    n_changes: int
    n_catalysts: int
    n_overdue: int
    path_profile: str
    secondary_code: str | None


class RatingRow(RatingBase, PriceInfo):
    a_code: str
    fin: FinCross | None


class KbRatings(Base):
    rows: list[RatingRow]
    price_date: str | None
    price_reason: str | None
    meta: KbMetaBrief
    fin_ready: bool


class PbPercentile(Base):
    pct: float | None
    current: float | None
    freq: Literal["M", "Q"]


class KbRatingsPb(Base):
    ok: bool
    reason: str | None
    rows: dict[str, PbPercentile]
    current_date: NotRequired[str | None]


class CoverageBrief(Base):
    company: str
    code: str | None
    vault: str
    coverage_level: str
    rating: str
    rating_raw: str
    target_raw: str
    currency: str
    rating_date: str
    latest_change_date: str
    latest_change_direction: str
    latest_change_title: str


class KbCoverage(Base):
    ok: bool
    reason: NotRequired[str]
    rows: dict[str, CoverageBrief]


class CatalystBase(Base):
    vault: str
    folder: str
    company: str
    code: str
    event: str
    date_raw: str
    start: str
    due: str
    type: str
    status: str
    overdue: bool
    path: str
    company_id: str


class Catalyst(CatalystBase):
    vault_dir: str


class KbCatalysts(Base):
    rows: list[Catalyst]
    meta: KbMetaBrief


class FollowupRow(Base):
    vault: str
    folder: str
    company: str
    code: str
    date: str
    title: str
    event_id: str
    path: str
    n: int
    point: str
    vault_dir: str


class KbFollowups(Base):
    rows: list[FollowupRow]
    meta: KbMetaBrief


class PendingItem(Base):
    group: str
    item: str
    detail: str


class PendingRow(PendingItem):
    vault: str
    folder: str
    company: str
    code: str
    path: str


class OrphanPending(PendingItem):
    vault: str
    folder: str


class VaultFolders(Base):
    lib: str
    folders: list[str]


class KbPending(Base):
    rows: list[PendingRow]
    no_profile: list[VaultFolders]
    skipped: list[VaultFolders]
    meta: KbMetaBrief


class Section(Base):
    key: str
    title: str
    md: str


class Profile(RatingBase, PriceInfo):
    master_name: str
    ticker_raw: str
    folder_code: str
    coverage_level_raw: str
    sections_json: str
    target_low: float | None
    target_high: float | None
    path_marginal: str
    vault_dir: str
    anchor_note: str
    sections: list[Section]
    catalysts: list[CatalystBase]
    pending: list[PendingItem]


class Change(Base):
    vault: str
    folder: str
    company: str
    code: str
    event_id: str
    date: str
    seq: int
    title: str
    heading: str
    event: str
    direction: str
    direction_raw: str
    evidence: str
    revision: str
    followup: str
    followups: list[str]
    format: str
    path: str
    vault_dir: str
    company_id: str
    has_profile: bool


class CompanyPayload(Base):
    code: str
    profiles: list[Profile]
    timeline: list[Change]
    orphan_pending: list[OrphanPending]
    meta: KbMetaBrief


# ================================================================ 首页
class Freshness(Base):
    key: str
    label: str
    level: Literal["warn", "info"]
    link: str
    status: Literal["ok", "stale", "missing"]
    latest: str | None
    expected: str | None
    note: str
    failed: NotRequired[dict[str, str | None]]


class CoverageRow(Base):
    company: str
    code: str | None
    vault: str
    industry: str
    rating: str
    rating_raw: str
    target_raw: str
    target_adj: float | None
    target_factor: float
    currency: str
    price: float | None
    price_currency: str | None
    price_date: str | None
    price_source: str | None
    upside: float | None
    upside_note: str
    rating_date: str
    latest_change_date: str
    latest_change_direction: str
    n_overdue: int
    implied: str
    deviation: str
    near_target: bool


class BriefCoverage(Base):
    rows: list[CoverageRow]
    price_date: str | None
    levels: list[str]
    buy_min: float
    sell_max: float


class BriefCatalysts(Base):
    """broad：日期宽泛（跨度超过 days 天）且区间覆盖今天的，单独一栏。"""

    upcoming: list[Catalyst]
    broad: list[Catalyst]
    overdue: list[Catalyst]
    days: int


class BriefChange(Base):
    vault: str
    vault_dir: str
    folder: str
    company: str
    code: str
    date: str
    seq: int
    title: str
    direction: str
    direction_raw: str
    path: str


class BriefChanges(Base):
    rows: list[BriefChange]
    days: int
    since: str


class DbSeen(Base):
    latest_period: str | None
    latest_mkt: str | None
    latest_cons: str | None
    size: int
    fingerprint: str
    error: str | None


class DbRecorded(Base):
    latest_period: str | None
    latest_mkt: NotRequired[str | None]
    latest_cons: NotRequired[str | None]
    size: int
    fingerprint: str
    host: str
    seen_at: str


class DbGuard(Base):
    status: Literal["ok", "older", "unknown", "none"]
    message: str
    current: NotRequired[DbSeen]
    recorded: NotRequired[DbRecorded | None]


class Brief(Base):
    today: str
    freshness: list[Freshness]
    coverage: BriefCoverage | None
    catalysts: BriefCatalysts | None
    changes: BriefChanges | None
    kb_reason: str | None
    finance_db: DbGuard


# ================================================================ 文档库
class DocMetaOut(Base):
    title: str
    type: str
    companies: list[DocCompanyRef]
    company_code: str
    company_name: str
    industry: str
    date: str


class DocRecord(DocMetaOut):
    note: NotRequired[str]
    id: str
    filename: str
    original_name: str
    path: str
    ext: str
    size: int
    sha256: str
    imported_at: str
    updated_at: str


class DocRemoved(DocRecord):
    trash: str | None


class Doc(DocRecord):
    missing: bool


class DocsPayload(Base):
    docs: list[Doc]
    types: list[str]
    industries: list[str]
    missing: int


class CompanyDocs(Base):
    docs: list[Doc]


class DocDuplicate(Base):
    id: str
    title: str
    path: str


class DocGuess(DocMetaOut):
    basis: list[str]


class UploadInfo(Base):
    upload_id: str
    name: str
    ext: str
    size: int
    sha256: str
    duplicate: DocDuplicate | None
    guess: DocGuess


class DocText(Base):
    text: str


# ================================================================ 数据中心
class DataGroup(Base):
    key: str
    label: str
    action: str
    where: Literal["workspace", "local"]
    datasets: list[DatasetInfo]
    last_run: str | None
    last_ids: list[str]
    can_rollback: bool


class DataGroups(Base):
    groups: list[DataGroup]
    legacy: list[str]


class GroupRolledBack(Base):
    group: str
    run_id: str | None
    rolled_back: dict[str, str]


class DatasetSample(Base):
    files: list[str]
    file: str | None
    total: int | None
    dtypes: NotRequired[dict[str, str]]
    columns: list[str]
    rows: list[list[Cell | bool]]
