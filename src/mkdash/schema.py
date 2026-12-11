"""データの読み込みと検証。

列名の表記ゆれは config/schema.yaml の aliases で吸収します。
誤りは「何行目の、どの列が、なぜ」を日本語で返し、取り込む前に止めます。
データの欠け（募集期間中に日付が抜けている など）は、注意として知らせます。
"""

from __future__ import annotations

import difflib
import io
import os
import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "config" / "schema.yaml"
SAMPLE_DIR = ROOT / "data" / "sample"  # CI・動作確認用の小さな合成データ（コミット対象）
PROVIDED_DIR = ROOT / "data" / "provided"  # 発注者の提供ダミーデータを置く場所（コミットしない）
CURRENT_DIR = ROOT / "data" / "current"  # 画面から取り込んだデータ（コミットしない）
BACKUP_DIR = ROOT / "data" / "backup"
DATASETS = ["ga4", "ads", "applications", "course_master"]
MAX_ROWS_SHOWN = 10


@dataclass
class Issue:
    level: str  # error / warning / info
    message: str
    rows: list[int] = field(default_factory=list)  # ファイル上の行番号（見出し行が1行目）

    def text(self) -> str:
        if not self.rows:
            return self.message
        shown = ", ".join(str(r) for r in self.rows[:MAX_ROWS_SHOWN])
        more = (
            f" ほか{len(self.rows) - MAX_ROWS_SHOWN}行" if len(self.rows) > MAX_ROWS_SHOWN else ""
        )
        return f"{self.message}（{shown}行目{more}）"


@dataclass
class LoadResult:
    name: str
    df: pd.DataFrame | None
    issues: list[Issue] = field(default_factory=list)
    column_map: dict[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not any(i.level == "error" for i in self.issues)

    def by_level(self, level: str) -> list[Issue]:
        return [i for i in self.issues if i.level == level]


def load_config(path: Path | str | None = None) -> dict:
    with open(path or CONFIG_PATH, encoding="utf-8") as f:
        return yaml.safe_load(f)


def _norm(s: str) -> str:
    return re.sub(r"[\s　_\-・]", "", str(s)).lower()


def read_table(source, filename: str = "") -> pd.DataFrame:
    """CSV（UTF-8 / Shift_JIS）または Excel を、すべて文字列として読む。"""
    name = filename or str(source)
    data = source.read() if hasattr(source, "read") else Path(source).read_bytes()
    if name.lower().endswith((".xlsx", ".xlsm")):
        return pd.read_excel(io.BytesIO(data), dtype=str)
    if not data.strip():
        return pd.DataFrame()
    last_err: Exception | None = None
    for enc in ("utf-8-sig", "cp932"):
        try:
            return pd.read_csv(io.BytesIO(data), dtype=str, encoding=enc, keep_default_na=False)
        except UnicodeDecodeError as e:
            last_err = e
    raise ValueError(
        f"文字コードを判別できませんでした（UTF-8 か Shift_JIS で保存してください）: {last_err}"
    )


def guess_dataset(raw: pd.DataFrame, cfg: dict) -> str | None:
    """列名から、どの種類のデータかを推定する（取り込み画面で種類を選び間違えたときの案内用）。"""
    best, score = None, 0
    for name, spec in cfg["datasets"].items():
        lookup = {
            _norm(k)
            for c, s in spec["columns"].items()
            for k in [c, s.get("label", ""), *s.get("aliases", [])]
            if k
        }
        hit = sum(_norm(c) in lookup for c in raw.columns)
        if hit > score:
            best, score = name, hit
    return best


def _map_columns(raw: pd.DataFrame, spec: dict) -> tuple[dict[str, str], list[Issue]]:
    issues: list[Issue] = []
    lookup: dict[str, str] = {}
    for canon, c in spec["columns"].items():
        for key in [canon, c.get("label", ""), *c.get("aliases", [])]:
            if key:
                lookup.setdefault(_norm(key), canon)
    mapping: dict[str, str] = {}
    used: dict[str, str] = {}
    for col in raw.columns:
        canon = lookup.get(_norm(col))
        if canon is None:
            continue
        if canon in used:
            label = spec["columns"][canon]["label"]
            issues.append(
                Issue(
                    "error",
                    f"列「{used[canon]}」と「{col}」が、どちらも「{label}」に当たります。どちらか一方を消してください",
                )
            )
            continue
        used[canon] = col
        mapping[col] = canon
    extra = [c for c in raw.columns if c not in mapping and not str(c).startswith("Unnamed")]
    if extra:
        issues.append(
            Issue(
                "info",
                f"使わない列があります（取り込みには影響しません）: {', '.join(map(str, extra))}",
            )
        )
    for canon, c in spec["columns"].items():
        if c.get("required", True) and canon not in used:
            hint = difflib.get_close_matches(
                c["label"], [str(x) for x in raw.columns], n=1, cutoff=0.4
            )
            tip = (
                f" 似た列「{hint[0]}」がある場合は、列名を「{c['label']}」に直してください。"
                if hint
                else ""
            )
            issues.append(
                Issue("error", f"必須の列「{c['label']}」が見つかりません。{tip}".strip())
            )
    return mapping, issues


def _clean_number(s: pd.Series) -> pd.Series:
    return s.astype(str).str.replace(r"[,\s¥￥円]", "", regex=True).replace({"": None, "nan": None})


def _alias_map(section: dict) -> dict[str, str]:
    out: dict[str, str] = {}
    for canon, v in section.items():
        aliases = v.get("aliases", []) if isinstance(v, dict) else (v or [])
        for key in [canon, *aliases]:
            if key:
                out[_norm(key)] = canon
    return out


def _parse_dates(s: pd.Series) -> pd.Series:
    """YYYY-MM-DD・YYYY/M/D・YYYYMMDD（GA4 の形式）を読む。"""
    s = s.str.strip()
    compact = s.str.fullmatch(r"\d{8}")
    out = pd.to_datetime(
        s.where(~compact).str.replace("/", "-").str.replace(".", "-"),
        errors="coerce",
        format="mixed",
    )
    out = out.where(~compact, pd.to_datetime(s.where(compact), format="%Y%m%d", errors="coerce"))
    return out.dt.normalize()


def _convert(df: pd.DataFrame, spec: dict, cfg: dict) -> list[Issue]:
    issues: list[Issue] = []
    rowno = df.index.to_series() + 2
    for canon, c in spec["columns"].items():
        if canon not in df.columns:
            continue
        label, typ = c["label"], c["type"]
        col = df[canon].astype("object")
        s = (
            col.where(col.notna(), "")
            .astype(str)
            .str.strip()
            .replace({"nan": "", "None": "", "<NA>": ""})
        )
        blank = s == ""
        if c.get("required", True) and blank.any():
            issues.append(Issue("error", f"「{label}」が空欄の行があります", rowno[blank].tolist()))
        if typ == "date":
            v = _parse_dates(s)
            bad = v.isna() & ~blank
            if bad.any():
                issues.append(
                    Issue(
                        "error",
                        f"「{label}」を日付として読めません（例: 2026-01-05 または 20260105）",
                        rowno[bad].tolist(),
                    )
                )
            df[canon] = v
        elif typ in ("int", "float"):
            v = pd.to_numeric(_clean_number(s), errors="coerce")
            bad = v.isna() & ~blank
            if bad.any():
                issues.append(
                    Issue("error", f"「{label}」に数値でない値があります", rowno[bad].tolist())
                )
            if typ == "int":
                frac = v.notna() & (v % 1 != 0)
                if frac.any():
                    issues.append(
                        Issue("error", f"「{label}」は整数で入力してください", rowno[frac].tolist())
                    )
            if "min" in c:
                low = v.notna() & (v < c["min"])
                if low.any():
                    issues.append(
                        Issue(
                            "error",
                            f"「{label}」が{c['min']}未満です（マイナスの値など）",
                            rowno[low].tolist(),
                        )
                    )
            df[canon] = v
        elif typ in ("channel", "platform"):
            amap = _alias_map(cfg["channels"] if typ == "channel" else cfg["platforms"])
            lut = {x: (amap.get(_norm(x)) if x else None) for x in pd.unique(s)}
            mapped = s.map(lut)
            unknown = mapped.isna() & ~blank
            if unknown.any():
                vals = sorted(set(s[unknown]))[:5]
                where = "channels" if typ == "channel" else "platforms"
                fallback = "Unassigned" if typ == "channel" else "（未登録の媒体）"
                issues.append(
                    Issue(
                        "warning",
                        f"「{label}」に未登録の値があり「{fallback}」として扱います: {', '.join(vals)}。config/schema.yaml の {where} に追加できます",
                        rowno[unknown].tolist(),
                    )
                )
                mapped = mapped.where(~unknown, "Unassigned" if typ == "channel" else s)
            df[canon] = mapped
        else:
            df[canon] = s.where(~blank, None)
    return issues


def validate(name: str, raw: pd.DataFrame, cfg: dict | None = None) -> LoadResult:
    """1種類のデータを検証し、正規化した DataFrame を返す。"""
    cfg = cfg or load_config()
    spec = cfg["datasets"][name]
    if raw is None or raw.empty or len(raw.columns) == 0:
        return LoadResult(name, None, [Issue("error", f"{spec['label']}のファイルが空です")])
    empty_row = raw.astype(str).apply(lambda col: col.str.strip().isin(["", "nan"])).all(axis=1)
    raw = raw.loc[~empty_row]
    mapping, issues = _map_columns(raw, spec)
    if any(i.level == "error" for i in issues):
        guess = guess_dataset(raw, cfg)
        if guess and guess != name:
            issues.append(
                Issue(
                    "error",
                    f"このファイルは「{cfg['datasets'][guess]['label']}」のようです。データの種類の選択を確認してください",
                )
            )
        return LoadResult(name, None, issues, mapping)
    df = raw[list(mapping)].rename(columns=mapping).reset_index(drop=True)
    for canon, c in spec["columns"].items():
        if canon not in df.columns and not c.get("required", True):
            df[canon] = None
    issues += _convert(df, spec, cfg)
    key = [k for k in spec.get("unique_key", []) if k in df.columns]
    if key:  # 他の誤りがあっても重複は確かめ、誤りをまとめて知らせる
        dup = df.duplicated(subset=key, keep=False)
        if dup.any():
            labels = "・".join(spec["columns"][k]["label"] for k in key)
            issues.append(
                Issue(
                    "error",
                    f"同じ{labels}の行が重複しています（二重に貼り付けていないか確認してください）",
                    (df.index[dup] + 2).tolist(),
                )
            )
    for chk in spec.get("checks", []):
        left, right = chk["left"], chk["right"]
        if left in df.columns and right in df.columns and df[left].notna().any():
            lv = df[left]
            rv = df[right]
            bad = lv.notna() & rv.notna() & (lv > rv)
            if bad.any():
                ll, rl = spec["columns"][left]["label"], spec["columns"][right]["label"]
                issues.append(
                    Issue(
                        chk.get("level", "warning"),
                        f"「{ll}」が「{rl}」を超えている行があります",
                        (df.index[bad] + 2).tolist(),
                    )
                )
    ok = not any(i.level == "error" for i in issues)
    return LoadResult(name, df if ok else None, issues, mapping)


def _ranges(days: pd.DatetimeIndex) -> str:
    """連続する日付をまとめて「08-12〜08-16」のように書く。"""
    if len(days) == 0:
        return ""
    days = days.sort_values()
    parts, start, prev = [], days[0], days[0]
    for d in days[1:]:
        if (d - prev).days == 1:
            prev = d
            continue
        parts.append(
            start.strftime("%Y-%m-%d") + ("" if start == prev else "〜" + prev.strftime("%m-%d"))
        )
        start = prev = d
    parts.append(
        start.strftime("%Y-%m-%d") + ("" if start == prev else "〜" + prev.strftime("%m-%d"))
    )
    return "、".join(parts[:5]) + (f" ほか{len(parts) - 5}件" if len(parts) > 5 else "")


def cross_check(results: dict[str, LoadResult]) -> list[Issue]:
    """データ同士の整合（講座ID・募集回ID・LP）と、募集期間中の日付の欠けを確かめる。"""
    issues: list[Issue] = []
    ms = results.get("course_master")
    if ms is None or ms.df is None:
        return issues
    m = ms.df
    terms = m.set_index("term_id")
    lps = set(m["landing_page"])
    data_end = max(
        (
            r.df["date"].max()
            for k, r in results.items()
            if k != "course_master" and r is not None and r.df is not None and len(r.df)
        ),
        default=None,
    )
    g = results.get("ga4")
    if g is not None and g.df is not None:
        unknown = sorted(set(g.df["landing_page"]) - lps)
        if unknown:
            issues.append(
                Issue(
                    "warning",
                    f"流入データに、講座目標マスタに無い LP があります: {', '.join(unknown[:5])}。講座の画面には表示されません",
                )
            )
    for name in ("ads", "applications"):
        r = results.get(name)
        if r is None or r.df is None:
            continue
        df = r.df
        unk = sorted(set(df["term_id"]) - set(terms.index))
        if unk:
            issues.append(
                Issue(
                    "warning",
                    f"{r.name}: 講座目標マスタに無い募集回IDがあります: {', '.join(unk[:5])}",
                )
            )
        known = df[df["term_id"].isin(terms.index)]
        mism = known["course_id"] != known["term_id"].map(terms["course_id"])
        if mism.any():
            issues.append(
                Issue(
                    "error",
                    f"{r.name}: 講座IDと募集回IDの組み合わせが講座目標マスタと合いません",
                    (known.index[mism] + 2).tolist(),
                )
            )
        st = known["term_id"].map(terms["recruitment_start"])
        en = known["term_id"].map(terms["recruitment_end"])
        out = (known["date"] < st) | (known["date"] > en)
        if out.any():
            issues.append(
                Issue(
                    "warning",
                    f"{r.name}: 募集期間の外の日付があります",
                    (known.index[out] + 2).tolist(),
                )
            )
    # 募集期間中の欠け（データの最終日まで）
    if data_end is not None:
        for t in m.itertuples():
            end = min(t.recruitment_end, data_end)
            if end < t.recruitment_start:
                continue
            days = pd.date_range(t.recruitment_start, end, freq="D")
            for name, label in (("applications", "申込の実績"), ("ads", "広告の実績")):
                r = results.get(name)
                if r is None or r.df is None:
                    continue
                have = pd.DatetimeIndex(r.df.loc[r.df["term_id"] == t.term_id, "date"].unique())
                if name == "ads" and len(have) == 0:
                    continue  # 広告を出していない募集回は対象外
                miss = days.difference(have)
                if len(miss):
                    issues.append(
                        Issue(
                            "warning",
                            f"{label}: {t.term_id} の募集期間中に、データの無い日があります（{_ranges(miss)}）",
                        )
                    )
            if g is not None and g.df is not None:
                have = pd.DatetimeIndex(
                    g.df.loc[g.df["landing_page"] == t.landing_page, "date"].unique()
                )
                miss = days.difference(have)
                if len(miss):
                    issues.append(
                        Issue(
                            "warning",
                            f"流入・キーイベント: {t.landing_page} に、データの無い日があります（{_ranges(miss)}）",
                        )
                    )
    return issues


def resolve_data_dir() -> Path:
    """表示に使うデータの場所。画面から取り込んだデータ → 提供データ → 合成サンプルの順に探す。

    環境変数 MKDASH_DATA_DIR があれば、その場所を使う（データ量の試験などに使う）。
    """
    if os.environ.get("MKDASH_DATA_DIR"):
        return Path(os.environ["MKDASH_DATA_DIR"])
    cfg = load_config()
    for d in (CURRENT_DIR, PROVIDED_DIR):
        if all((d / cfg["datasets"][n]["file_name"]).exists() for n in DATASETS):
            return d
    return SAMPLE_DIR


def data_source_label(d: Path) -> str:
    return {
        CURRENT_DIR: "画面から取り込んだデータ",
        PROVIDED_DIR: "提供ダミーデータ（data/provided）",
        SAMPLE_DIR: "合成サンプル（動作確認用）",
    }.get(d, str(d))


def load_all(data_dir: Path | str | None = None, cfg: dict | None = None) -> dict[str, LoadResult]:
    cfg = cfg or load_config()
    d = Path(data_dir) if data_dir else resolve_data_dir()
    out: dict[str, LoadResult] = {}
    for name in DATASETS:
        f = d / cfg["datasets"][name]["file_name"]
        if not f.exists():
            out[name] = LoadResult(name, None, [Issue("error", f"{f.name} がありません")])
            continue
        out[name] = validate(name, read_table(f), cfg)
    return out


def to_csv_frame(name: str, df: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """保存用に、日付を文字列にした表を作る。"""
    out = df.copy()
    for c, spec in cfg["datasets"][name]["columns"].items():
        if spec["type"] == "date" and c in out.columns:
            out[c] = pd.to_datetime(out[c]).dt.strftime("%Y-%m-%d")
    return out


def save_dataset(
    name: str, df: pd.DataFrame, cfg: dict | None = None, dest: Path = CURRENT_DIR
) -> Path:
    """検証済みデータを保存する。前のファイルは data/backup に退避する。"""
    cfg = cfg or load_config()
    dest.mkdir(parents=True, exist_ok=True)
    target = dest / cfg["datasets"][name]["file_name"]
    if target.exists():
        bdir = BACKUP_DIR / datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        bdir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(target, bdir / target.name)
    to_csv_frame(name, df, cfg).to_csv(target, index=False)
    return target


def ensure_current_initialized(cfg: dict | None = None) -> None:
    """data/current が不完全なら、いま表示しているデータで補う（初回の取り込み用）。"""
    cfg = cfg or load_config()
    src = resolve_data_dir()
    CURRENT_DIR.mkdir(parents=True, exist_ok=True)
    for n in DATASETS:
        fn = cfg["datasets"][n]["file_name"]
        if not (CURRENT_DIR / fn).exists() and (src / fn).exists():
            shutil.copy2(src / fn, CURRENT_DIR / fn)
