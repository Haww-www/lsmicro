#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
annotations.py —— 样本注释（metadata）的读取、匹配与结果组装

职责
    - 读取 db/species/<species>/metadata.tsv（也支持 .txt / .csv、全局 db/metadata.tsv）
    - 读取 db/ref_genome_list.tsv（species -> assembly accession），供 Summary / Node details 使用
    - 把文件里的样本名和树的叶名做宽松匹配（大小写 / 版本号 / 扩展名 / 路径前缀）
    - 组装前端需要的 metadata（key = newick 叶名，value = {isUser, Country, Host, label}）
    - 组装注释诊断信息 annotation（source / rows / matched / missing / expected_samples），
      前端用它解释「为什么节点没有颜色」

对外函数
    clean_sample_name(raw)                    用户样本名清洗，空值回退 "Your sample"
    parse_metadata_file(path, species)        解析用户上传 / db 里的注释文件
    is_metadata_filename(name)                判断一个上传文件是否是注释表（只看 .tsv/.txt/.csv）
    lookup_sample_annotation(table, name)     按样本名查 country / host（批量上传时用）
    detect_ref_accession(species)             查参考基因组 accession（优先 ref_genome_list.tsv）
    build_result_payload(result, user_samples, user_annotation, sample_name)
                                              给 pipeline 的结果补 metadata + annotation，
                                              并把绝对路径脱敏成页面可见的相对写法

匹配规则（宽松但要求唯一）
    1. 先用原始名字精确匹配
    2. 失败后按「名字变体」匹配：去路径 / 扩展名 / 版本号 / 分隔符（GCA_x.1 vs gca_x）
    3. 一个变体命中多个样本时放弃匹配，避免把注释挂到错误的样本上
"""

from __future__ import annotations

import csv
import logging
import re
from pathlib import Path
from typing import Any, Optional

try:  # 常规启动方式：在 evotree 目录执行 python routes.py / flask --app routes:create_app run
    from config import DB_DIR, DEFAULT_SAMPLE_NAME, public_path
    from newick import extract_leaves
    from pipeline import USER_SAMPLE_ID
except ImportError:  # 作为包导入时（主站 web.py / flask --app evotree.routes:create_app run）
    from .config import DB_DIR, DEFAULT_SAMPLE_NAME, public_path  # type: ignore[no-redef]
    from .newick import extract_leaves  # type: ignore[no-redef]
    from .pipeline import USER_SAMPLE_ID  # type: ignore[no-redef]

logger = logging.getLogger("evotree.annotations")

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

# 注释文件里可以出现的列名别名（识别表头用，列顺序随意；中英文都支持）
_METADATA_COLUMN_ALIASES = {
    # 样本列
    "sample": "sample", "samples": "sample", "sample_name": "sample",
    "sample_id": "sample", "sampleid": "sample", "name": "sample", "id": "sample",
    "accession": "sample", "accession_number": "sample", "genome": "sample",
    "genome_name": "sample", "strain": "sample", "isolate": "sample",
    "assembly": "sample", "file": "sample", "filename": "sample",
    "样本": "sample", "样本名": "sample", "样本名称": "sample", "样本编号": "sample",
    "名称": "sample", "菌株": "sample", "基因组": "sample",
    # assembly accession 列：只作为 key 的备用名（表里同时有 id 和 assembly_accession 时，
    # 目录名可能是任意一个，两个都注册进索引才能匹配上）
    "assembly_accession": "accession", "assembly_accession_number": "accession",
    "genbank_accession": "accession", "refseq_accession": "accession",
    "ncbi_accession": "accession", "assembly_id": "accession",
    # 采集地列
    "country": "country", "country_of_origin": "country", "location": "country",
    "geo": "country", "geography": "country", "region": "country", "place": "country",
    "collection": "country",
    "国家": "country", "采集地": "country", "采集地点": "country", "地点": "country",
    "地区": "country",
    # 宿主列
    "host": "host", "host_species": "host", "source": "host",
    "isolation_source": "host", "isolated_from": "host",
    "宿主": "host", "来源": "host", "分离来源": "host",
    # 物种列（可选，多物种共用一个注释文件时用来过滤）
    "species": "species", "organism": "species", "物种": "species", "菌种": "species",
}

# 注释文件候选文件名（db 里按惯例优先读这几个名字；上传时文件名不固定）
_METADATA_FILENAMES = ("metadata.tsv", "metadata.txt", "metadata.csv")

# 用户上传的注释文件只按扩展名识别，名字随意（samples.tsv / annotation.csv / 中文名.txt 都可以）
METADATA_FILE_SUFFIXES = (".tsv", ".txt", ".csv")

# 表里可能写成文件名而不是目录名，比较时去掉这些后缀
_NAME_SUFFIXES = (".gz", ".fna", ".fa", ".fasta", ".fas", ".vcf", ".txt", ".tsv")

# 代表参考基因组本身的叶名（历史库里如果有 Reference/ 目录，它就等价于 ref.fa）
_REFERENCE_LEAF_NAMES = {
    "reference", "ref", "referencegenome", "refgenome",
}

# 参考基因组清单：<DB_DIR>/ref_genome_list.tsv，两列（species, accession）
_REF_GENOME_LIST_FILENAME = "ref_genome_list.tsv"
_REF_LIST_SPECIES_COLUMNS = {"species", "organism", "species_name", "物种", "菌种"}
_REF_LIST_ACCESSION_COLUMNS = {
    "accession", "assembly", "assembly_accession", "assembly_accession_number",
    "refseq_accession", "genbank_accession", "ncbi_accession", "登录号", "组装号",
}

# ref/ 目录下保留原始下载文件名时形如 <Genus>_<species>_GCF_000005845.2.fna
_ACCESSION_RE = re.compile(r"(GC[AF]_\d+(?:\.\d+)?)", re.IGNORECASE)


# ---------------------------------------------------------------------------
# 名字归一化
# ---------------------------------------------------------------------------


def _strip_name_suffix(name: str) -> str:
    """把 'GCA_000167415.1.fna.gz' 归一成 'GCA_000167415.1'，便于和目录名比较。"""
    base = (name or "").strip()
    lowered = base.lower()
    if lowered.endswith(".gz"):
        base = base[:-3]
        lowered = base.lower()
    for suffix in _NAME_SUFFIXES:
        if lowered.endswith(suffix):
            return base[: -len(suffix)]
    return base


def _normalize_species_name(name: str) -> str:
    """物种名归一化：忽略大小写与 _ - . 等分隔符/多余空白（E_coli 与 'E. coli' 视为同名）。"""
    text = (name or "").strip().lower()
    text = re.sub(r"[_\-.,]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


# ---------------------------------------------------------------- 国家 / 宿主归一化
# 用户上传的注释文件里，国家可能写成 "USA" / "U.S.A." / "usa" / "United States"，
# 也可能直接写 ISO 代码 "US" / "CHN"。这里统一折叠成一份规范英文名，
# 前端图例与配色才不会因为写法不同被拆成多个类别。
_COUNTRY_ALIASES: dict[str, tuple[str, ...]] = {
    "China": ("china", "prc", "chn", "cn", "p.r. china", "people's republic of china", "mainland china"),
    "United States": ("united states", "united states of america", "usa", "us", "u.s.", "u.s.a.", "america"),
    "United Kingdom": ("united kingdom", "uk", "u.k.", "gbr", "gb", "great britain", "britain",
                       "england", "scotland", "wales", "northern ireland"),
    "Australia": ("australia", "aus", "au"),
    "Austria": ("austria", "aut", "at", "osterreich", "österreich"),
    "Bangladesh": ("bangladesh", "bgd", "bd"),
    "Belgium": ("belgium", "bel", "be", "belgie", "belgië"),
    "Brazil": ("brazil", "bra", "br", "brasil"),
    "Cameroon": ("cameroon", "cmr", "cm"),
    "Canada": ("canada", "can", "ca"),
    "Chile": ("chile", "chl", "cl"),
    "Cuba": ("cuba", "cub", "cu"),
    "Czech Republic": ("czech republic", "czechia", "cze", "cz"),
    "Denmark": ("denmark", "dnk", "dk", "danmark"),
    "Egypt": ("egypt", "egy", "eg"),
    "Estonia": ("estonia", "est", "ee"),
    "Finland": ("finland", "fin", "fi", "suomi"),
    "France": ("france", "fra", "fr"),
    "Germany": ("germany", "deu", "de", "deutschland"),
    "Guadeloupe": ("guadeloupe", "glp", "gp"),
    "Hungary": ("hungary", "hun", "hu"),
    "India": ("india", "ind", "in"),
    "Indonesia": ("indonesia", "idn", "id"),
    "Ireland": ("ireland", "irl", "ie", "republic of ireland"),
    "Israel": ("israel", "isr", "il"),
    "Italy": ("italy", "ita", "it", "italia"),
    "Japan": ("japan", "jpn", "jp"),
    "Kenya": ("kenya", "ken", "ke"),
    "Laos": ("laos", "lao", "la"),
    "Malaysia": ("malaysia", "mys", "my"),
    "Mexico": ("mexico", "mex", "mx", "méxico"),
    "Nepal": ("nepal", "npl", "np"),
    "Netherlands": ("netherlands", "the netherlands", "holland", "nld", "nl"),
    "New Zealand": ("new zealand", "nzl", "nz"),
    "Nigeria": ("nigeria", "nga", "ng"),
    "Norway": ("norway", "nor", "no", "norge"),
    "Pakistan": ("pakistan", "pak", "pk"),
    "Paraguay": ("paraguay", "pry", "py"),
    "Peru": ("peru", "per", "pe", "perú"),
    "Poland": ("poland", "pol", "pl", "polska"),
    "Portugal": ("portugal", "prt", "pt"),
    "Russia": ("russia", "russian federation", "rus", "ru"),
    "Rwanda": ("rwanda", "rwa", "rw"),
    "Singapore": ("singapore", "sgp", "sg"),
    "South Africa": ("south africa", "zaf", "za"),
    "South Korea": ("south korea", "korea", "republic of korea", "korea, republic of",
                    "kor", "kr"),
    "Spain": ("spain", "esp", "es", "espana", "españa"),
    "Sri Lanka": ("sri lanka", "lka", "lk"),
    "Sweden": ("sweden", "swe", "se", "sverige"),
    "Switzerland": ("switzerland", "che", "ch", "suisse", "schweiz"),
    "Taiwan": ("taiwan", "twn", "tw"),
    "Tanzania": ("tanzania", "tza", "tz", "united republic of tanzania"),
    "Thailand": ("thailand", "tha", "th"),
    "Turkey": ("turkey", "turkiye", "türkiye", "tur", "tr"),
    "Ukraine": ("ukraine", "ukr", "ua"),
    "Uruguay": ("uruguay", "ury", "uy"),
    "Viet Nam": ("viet nam", "vietnam", "vnm", "vn"),
    "Unknown": ("unknown", "unk", "na", "n/a", "none", "null", "not collected",
                "not applicable", "missing", "-", "?", "未知", "未注明", "不详"),
}

_COUNTRY_SMALL_WORDS = {"and", "of", "the", "da", "de", "del", "los", "las"}


def _country_key(value: str) -> str:
    """把国家写法折叠成可比较的 key：小写、去标点、压缩空白（U.S.A. 与 usa 变成同一个）。"""
    text = (value or "").strip().lower()
    text = re.sub(r"[.,'’`\"]", "", text)
    return re.sub(r"\s+", " ", text).strip()


_COUNTRY_LOOKUP: dict[str, str] = {
    _country_key(alias): canonical
    for canonical, aliases in _COUNTRY_ALIASES.items()
    for alias in aliases
}


def _title_case_country(text: str) -> str:
    """未收录的国家名：全大写/全小写的按标题格式整理，混写的（如 Viet Nam）保持原样。"""
    words: list[str] = []
    for index, word in enumerate(text.split(" ")):
        lowered = word.lower()
        if index and lowered in _COUNTRY_SMALL_WORDS:
            words.append(lowered)
        elif word.islower() or word.isupper():
            words.append(lowered.capitalize())
        else:
            words.append(word)
    return " ".join(words)


def normalize_country(value: str) -> str:
    """
    国家名归一化，忽略大小写与标点，并把常见缩写/ISO 代码展开成规范英文名。

    USA / usa / U.S.A. / US -> United States，CHN / china -> China，UK / GBR -> United Kingdom。
    未收录的写法只做大小写与空白整理，不会被丢弃。
    """
    text = re.sub(r"\s+", " ", (value or "")).strip()
    if not text:
        return ""
    key = _country_key(text)
    if not key:
        return ""
    canonical = _COUNTRY_LOOKUP.get(key)
    if canonical:
        return canonical
    if re.fullmatch(r"[a-z]{2,3}", key):
        return key.upper()          # 未收录的两/三字母代码：统一大写，便于人工识别
    return _title_case_country(text)


def normalize_host(value: str) -> str:
    """
    宿主名归一化：折叠空白；全大写或全小写的统一成「首字母大写」，
    混合大小写（Gallus gallus）保持原样，避免破坏学名。
    """
    text = re.sub(r"\s+", " ", (value or "")).strip()
    if not text:
        return ""
    if text.islower() or text.isupper():
        return text[:1].upper() + text[1:].lower()
    return text


# 常见同义写法 → 库里的 5 个宿主；与前端 tree.js 的 HOST_ALIASES 保持一致，
# 避免用户在建树后把宿主改成 "Cattle" 时被当成一个新宿主。
_HOST_ALIASES: dict[str, str] = {
    "cattle": "Cow",
    "bovine": "Cow",
    "cow": "Cow",
    "pig": "Pig",
    "swine": "Pig",
    "hog": "Pig",
    "chicken": "Chicken",
    "poultry": "Chicken",
    "hen": "Chicken",
    "sheep": "Sheep",
    "ovine": "Sheep",
    "goat": "Goat",
    "caprine": "Goat",
}


def canonical_host(value: str) -> str:
    """宿主 → 已知 5 个宿主之一（同义写法 / 大小写），否则返回归一化后的原值。"""
    label = normalize_host(value)
    if not label:
        return ""
    return _HOST_ALIASES.get(label.lower(), label)


def _name_variants(name: str) -> set[str]:
    """
    生成用于宽松匹配的名字变体：

        - 去掉引号与路径前缀（snippy_samples/GCA_x -> GCA_x）
        - 去掉文件扩展名（GCA_x.fna.gz -> GCA_x）
        - 去掉版本号后缀（GCA_x.1 -> GCA_x）
        - 去掉所有分隔符（GCA_x -> gca x → gcax，前面加 "squeezed:" 前缀避免混淆）

    只在精确匹配失败时使用，且要求「唯一命中」，避免把注释挂到错误的样本上。
    """
    text = (name or "").strip().strip("'\"")
    text = text.replace("\\", "/").rsplit("/", 1)[-1]
    text = _strip_name_suffix(text).strip()
    if not text:
        return set()

    lowered = text.lower()
    variants = {lowered}
    no_version = re.sub(r"\.\d+$", "", lowered).strip()
    if no_version:
        variants.add(no_version)
    squeezed = re.sub(r"[\s_.\-]+", "", lowered)
    if squeezed:
        variants.add("squeezed:" + squeezed)
    return {variant for variant in variants if variant}


# ---------------------------------------------------------------------------
# 注释文件定位与解析
# ---------------------------------------------------------------------------


def _metadata_candidates(species: str) -> list[Path]:
    """
    注释文件候选路径，按优先级排列：

        1) db/species/<species>/metadata.tsv（以及 .txt / .csv）
        2) 大小写 / 下划线写法不同的同名物种目录（E_coli vs E. coli）
        3) 全局 db/metadata.tsv（多物种共用一份注释时用）
        4) db/species/*/ 下唯一的注释文件（仅在只有一份时兜底，避免读错物种）
    """
    candidates: list[Path] = []
    species_root = DB_DIR / "species"

    def add(path: Path) -> None:
        if path not in candidates:
            candidates.append(path)

    if species:
        for filename in _METADATA_FILENAMES:
            add(species_root / species / filename)

        normalized = _normalize_species_name(species)
        if species_root.is_dir() and normalized:
            for child in sorted(species_root.iterdir()):
                if not child.is_dir() or child.name == species:
                    continue
                if _normalize_species_name(child.name) != normalized:
                    continue
                for filename in _METADATA_FILENAMES:
                    add(child / filename)

    for filename in _METADATA_FILENAMES:
        add(DB_DIR / filename)

    if species_root.is_dir():
        found = sorted(
            path
            for child in species_root.iterdir()
            if child.is_dir()
            for path in (child / name for name in _METADATA_FILENAMES)
            if path.is_file()
        )
        if len(found) == 1:
            add(found[0])

    return candidates


def _split_metadata_line(line: str) -> list[str]:
    """
    切分一行注释：Tab -> 逗号（CSV）-> 连续空白（手写 / Excel 粘贴）。

    列数达到 3 就直接按 Tab 用；否则取「列数最多」的那种切法，尽量不丢列。
    """
    text = (line or "").strip()
    if not text:
        return []

    tab_fields = [field.strip() for field in text.split("\t")]
    if len(tab_fields) >= 3:
        return tab_fields

    splits = [tab_fields]
    if "," in text:
        splits.append([field.strip() for field in text.split(",")])
    if re.search(r"\s", text):
        splits.append([field for field in re.split(r"\s+", text) if field])
    return max(splits, key=len)


def parse_metadata_file(path: Path, species: str) -> dict[str, dict[str, str]]:
    """
    解析一个注释文件：sample / country / host，另可带 species 列做过滤。

    规则：
        - # 开头为注释；空行跳过
        - 第一行若是表头（sample/country/host/...，中英文均可），按表头决定列顺序
        - 没有表头时默认按 sample / country / host 顺序
        - 有 species 列且物种不匹配的行会被跳过；若过滤后一行都不剩，
          则退回「不过滤」（宁可多注释几条，也不让整份文件失效）
    """
    try:
        # utf-8-sig：兼容用记事本/Excel 保存时带 BOM 的文件
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError as exc:
        logger.warning("failed to read annotation file %s: %s", path, exc)
        return {}
    except UnicodeDecodeError as exc:
        logger.warning("annotation file %s is not UTF-8 text: %s", path, exc)
        return {}

    column_map: dict[str, int] = {"sample": 0, "country": 1, "host": 2}
    # 先收行，再统一做 species 过滤：这样可以判断“过滤后是否一行不剩”
    # 每行：(sample, accession, species_value, entry)
    rows: list[tuple[str, str, str, dict[str, str]]] = []

    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        fields = _split_metadata_line(line)
        if not fields:
            continue

        aliases = [_METADATA_COLUMN_ALIASES.get(field.strip().lower()) for field in fields]
        mapped = [alias for alias in aliases if alias]
        # 至少认出一半列，且包含样本列或 accession 列，才当成表头（允许额外的未知列，如 Year）
        if len(mapped) >= 2 and ("sample" in mapped or "accession" in mapped):
            column_map = {}
            for index, alias in enumerate(aliases):
                if alias:
                    column_map.setdefault(alias, index)  # 同名列只取第一个
            continue

        sample_index = column_map.get("sample")
        accession_index = column_map.get("accession")
        country_index = column_map.get("country", 1)
        host_index = column_map.get("host", 2)
        species_index = column_map.get("species")

        sample = ""
        if sample_index is not None and sample_index < len(fields):
            sample = fields[sample_index]
        accession = ""
        if accession_index is not None and accession_index < len(fields):
            accession = fields[accession_index]
        if not sample and not accession:
            continue

        entry: dict[str, str] = {}
        if country_index < len(fields) and fields[country_index]:
            # 忽略大小写与标点，并把 USA / CHN / UK 之类的缩写统一成规范英文名
            country = normalize_country(fields[country_index])
            if country:
                entry["Country"] = country
        if host_index < len(fields) and fields[host_index]:
            host = normalize_host(fields[host_index])
            if host:
                entry["Host"] = host
        if not entry:
            continue

        species_value = ""
        if species_index is not None and species_index < len(fields):
            species_value = fields[species_index]
        rows.append((sample or accession, accession, species_value, entry))

    def build(source_rows: list[tuple[str, str, str, dict[str, str]]]) -> dict[str, dict[str, str]]:
        table: dict[str, dict[str, str]] = {}
        seen: dict[str, str] = {}       # 小写 key -> 首次出现的原始写法，用于忽略大小写的去重

        def add(name: str, entry: dict[str, str]) -> None:
            if not name:
                return
            lowered = name.lower()
            if lowered in seen:
                return                  # 忽略大小写后重复：保留第一行，避免同名键歧义
            seen[lowered] = name
            table[name] = entry

        for sample, accession, _species_value, entry in source_rows:
            add(sample, entry)
            # 同时有 id 与 assembly_accession 时，两种写法都能匹配到同一行
            add(accession, entry)
        return table

    table = build(rows)
    if species:
        normalized_species = _normalize_species_name(species)
        filtered = [
            row for row in rows
            if not row[2] or _normalize_species_name(row[2]) == normalized_species
        ]
        filtered_table = build(filtered)
        if filtered_table:
            table = filtered_table
        elif rows:
            logger.warning(
                "annotation file %s has a species column but no row matches %r; "
                "using every row instead",
                path,
                species,
            )
    return table


def load_db_metadata(species: str) -> tuple[dict[str, dict[str, str]], Optional[Path]]:
    """
    读取参考样本的注释信息，第一个解析出内容的文件生效。

    格式（分隔符可用 Tab / 逗号 / 连续空白；# 开头为注释，允许缺列，中英文表头皆可）：
        sample  country  host
        GCA_000167415.1  China  chicken

    key 是样本名 = snippy_samples 下的目录名 = newick 叶名。
    返回 (注释表, 生效文件路径)；文件不存在时返回 ({}, None)，不影响主流程。
    """
    candidates = _metadata_candidates(species)
    for path in candidates:
        if not path.is_file():
            continue
        table = parse_metadata_file(path, species)
        if table:
            logger.info("loaded %d annotation row(s) from %s", len(table), path)
            return table, path

    logger.info(
        "no usable annotation file for species %r (tried: %s)",
        species,
        ", ".join(str(path) for path in candidates) or "(no candidate path)",
    )
    return {}, None


# ---------------------------------------------------------------------------
# 叶名 -> 注释
# ---------------------------------------------------------------------------


_REF_LIST_CACHE: dict[str, Any] = {"path": "", "key": None, "table": {}}


def _load_ref_genome_list() -> dict[str, str]:
    """
    读取 <DB_DIR>/ref_genome_list.tsv，返回 {归一化物种名: accession}。

    表头至少要有 species / accession 两列（大小写、下划线、空格都兼容）；
    文件不存在或表头无法识别时返回空字典，由调用方决定是否回退旧逻辑。
    结果按文件 mtime + 大小缓存，改动文件后无需重启服务。
    """
    path = Path(DB_DIR) / _REF_GENOME_LIST_FILENAME
    try:
        info = path.stat()
    except OSError:
        return {}

    cache_key = (info.st_mtime_ns, info.st_size)
    if _REF_LIST_CACHE.get("path") == str(path) and _REF_LIST_CACHE.get("key") == cache_key:
        return _REF_LIST_CACHE["table"]

    table: dict[str, str] = {}
    try:
        with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as handle:
            reader = csv.reader(handle, delimiter="\t")
            header = next(reader, None) or []
            species_col: Optional[int] = None
            accession_col: Optional[int] = None
            for index, cell in enumerate(header):
                name = re.sub(r"[\s\-]+", "_", (cell or "").strip().lower())
                if species_col is None and name in _REF_LIST_SPECIES_COLUMNS:
                    species_col = index
                elif accession_col is None and name in _REF_LIST_ACCESSION_COLUMNS:
                    accession_col = index
            if species_col is not None and accession_col is not None:
                for row in reader:
                    if len(row) <= max(species_col, accession_col):
                        continue
                    species = _normalize_species_name(row[species_col])
                    match = _ACCESSION_RE.search(row[accession_col] or "")
                    if species and match:
                        table.setdefault(species, match.group(1).upper())
    except OSError as exc:
        logger.warning("cannot read %s: %s", path, exc)
        return {}

    _REF_LIST_CACHE.update(path=str(path), key=cache_key, table=table)
    return table


def _detect_ref_accession_from_files(species: str) -> str:
    """旧逻辑：从 db/species/<species>/ref/ 的文件名里找 GCF/GCA（清单文件缺失时兜底）。"""
    species_root = Path(DB_DIR) / "species"
    ref_dir: Optional[Path] = species_root / species / "ref"
    if not ref_dir.is_dir():
        # 物种目录写法可能不同（E_coli vs E. coli），按归一化名字再找一次
        target = _normalize_species_name(species)
        ref_dir = None
        if species_root.is_dir():
            for child in sorted(species_root.iterdir()):
                if child.is_dir() and _normalize_species_name(child.name) == target:
                    ref_dir = child / "ref"
                    break
    if ref_dir is None or not ref_dir.is_dir():
        return ""

    for path in sorted(ref_dir.iterdir()):
        if not path.is_file():
            continue
        match = _ACCESSION_RE.search(path.name)
        if match:
            return match.group(1).upper()
    return ""


def detect_ref_accession(species: str) -> str:
    """
    物种 -> 参考基因组 assembly accession。

    优先读 <DB_DIR>/ref_genome_list.tsv（建库时登记的 species -> accession）；
    清单文件不存在时才回退到旧的「扫描 ref/ 文件名」逻辑。
    物种在清单里没有登记时返回空字符串（不猜测）。
    """
    name = (species or "").strip()
    if not name:
        return ""

    table = _load_ref_genome_list()
    if table:
        return table.get(_normalize_species_name(name), "")
    return _detect_ref_accession_from_files(name)


def is_reference_leaf(name: str, ref_accession: str = "") -> bool:
    """判断叶名是否代表参考基因组本身：name 为 Reference/ref，或直接用 accession 命名。"""
    text = _strip_name_suffix((name or "").strip())
    if not text:
        return False
    squeezed = re.sub(r"[\s_\-]+", "", text).lower()
    if squeezed in _REFERENCE_LEAF_NAMES:
        return True
    if ref_accession and text.upper().startswith(ref_accession.upper()):
        return True
    return False


def _annotation_index(table: dict[str, dict[str, str]]) -> dict[str, list[str]]:
    """预先建好「名字变体 -> 原始 sample 名」索引，避免每个叶节点都重复计算。"""
    index: dict[str, list[str]] = {}
    for key in table:
        for variant in _name_variants(key):
            index.setdefault(variant, []).append(key)
    return index


def lookup_annotation(
    table: dict[str, dict[str, str]],
    index: dict[str, list[str]],
    name: str,
) -> Optional[dict[str, str]]:
    """
    查找叶名对应的注释：先精确匹配，再按变体匹配（去路径 / 扩展名 / 版本号 / 分隔符）。

    变体匹配要求「唯一命中」；多个候选命中时放弃，避免把注释挂到错误的样本上。
    """
    if not table or not name:
        return None
    if name in table:
        return table[name]

    for variant in sorted(_name_variants(name)):
        keys = index.get(variant) or []
        if len(keys) == 1:
            return table[keys[0]]
    return None


def clean_sample_name(raw: Optional[str]) -> str:
    """用户自定义样本名：折叠空白、去掉控制字符、限长 60；空值回退默认名。"""
    text = re.sub(r"\s+", " ", (raw or "")).strip()
    text = "".join(char for char in text if char.isprintable())[:60].strip()
    return text or DEFAULT_SAMPLE_NAME


def is_metadata_filename(name: str) -> bool:
    """
    判断一个上传文件是否是注释文件：只看扩展名（.tsv / .txt / .csv），文件名不固定。

    这样 samples.tsv、annotation.csv、中文名.txt 都能直接用；
    内容格式（表头 sample / country / host）由 parse_metadata_file 识别。
    """
    basename = Path(str(name or "")).name.lower()
    return bool(basename) and basename.endswith(METADATA_FILE_SUFFIXES)


def lookup_sample_annotation(
    table: dict[str, dict[str, str]],
    name: str,
) -> Optional[dict[str, str]]:
    """
    按上传文件名（或文件名去掉扩展名）查一条注释，用于给批量上传的样本打 country / host。

    与 lookup_annotation 共用同一套宽松匹配规则；表为空或没命中时返回 None。
    """
    if not table or not name:
        return None
    return lookup_annotation(table, _annotation_index(table), name)


# ---------------------------------------------------------------------------
# 结果组装
# ---------------------------------------------------------------------------


def build_metadata(
    result: dict[str, Any],
    user_samples: Optional[list[dict[str, Any]]] = None,
    user_annotation: Optional[dict[str, str]] = None,
    sample_name: str = "",
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """
    构造前端 metadata（key = newick 叶名），并返回一份「注释加载诊断」信息。

    metadata
        {"GCA_000167415.1": {"isUser": false, "Country": "China", "Host": "chicken"},
         "USER_1": {"isUser": true, "label": "sampleA", "Country": "China", "Host": "chicken"}}
    annotation_info（只写日志 / 控制台，页面不再展示）
        {"source": 生效文件（相对路径）, "rows": 行数, "matched": 命中数,
         "leaf_total": 参考叶数, "missing": 未命中的叶名, "expected_samples": 文件里的样本名}

    user_samples 是批量上传的样本列表（id / label / country / host）；
    只传 user_annotation + sample_name 时按旧的单样本逻辑处理。
    """
    user_map: dict[str, dict[str, str]] = {}
    for item in user_samples or []:
        sample_id = str(item.get("id") or "").strip()
        if not sample_id:
            continue
        user_map[sample_id] = {
            "label": clean_sample_name(str(item.get("label") or item.get("name") or sample_id)),
            # 与 db 里的写法保持一致：否则用户手填 "cow" 会和库里的 "Cow" 变成两个图例
            "country": normalize_country(str(item.get("country") or "").strip()),
            "host": normalize_host(str(item.get("host") or "").strip()),
        }

    if not user_map:
        user_sample = str(result.get("user_sample") or USER_SAMPLE_ID)
        user_map[user_sample] = {
            "label": clean_sample_name(sample_name),
            "country": normalize_country(str((user_annotation or {}).get("country") or "").strip()),
            "host": normalize_host(str((user_annotation or {}).get("host") or "").strip()),
        }

    leaves = extract_leaves(str(result.get("newick") or ""))
    # 兜底：即使 newick 解析异常，也保证前端能找到用户样本
    for sample_id in user_map:
        if sample_id not in leaves:
            leaves.append(sample_id)

    # 参考样本注释：来自 db/species/<species>/metadata.tsv（或全局 db/metadata.tsv）
    db_meta, source = load_db_metadata(str(result.get("species") or ""))
    db_index = _annotation_index(db_meta)

    # 参考基因组本身的 accession：优先来自 db/ref_genome_list.tsv
    ref_accession = detect_ref_accession(str(result.get("species") or ""))

    metadata: dict[str, dict[str, Any]] = {}
    matched: list[str] = []
    missing: list[str] = []

    for name in leaves:
        entry: dict[str, Any] = {"isUser": name in user_map}
        if entry["isUser"]:
            info = user_map[name]
            entry["label"] = info["label"] or name
            if info["country"]:
                entry["Country"] = info["country"]
            if info["host"]:
                entry["Host"] = info["host"]
        else:
            is_reference = is_reference_leaf(name, ref_accession)
            annotation = lookup_annotation(db_meta, db_index, name)
            if annotation:
                entry.update(annotation)
                matched.append(name)
            elif not is_reference:
                # 参考基因组叶通常不在 metadata.tsv 里，不算注释缺失
                missing.append(name)
            if is_reference:
                entry["isReference"] = True
                entry["label"] = "Reference"
                if ref_accession:
                    entry["accession"] = ref_accession
        metadata[name] = entry

    annotation_info: dict[str, Any] = {
        # 只回传相对路径（db/...），不要把服务器绝对目录暴露到页面上
        "source": public_path(source),
        "file_found": bool(source),
        "rows": len(db_meta),
        "leaf_total": len(matched) + len(missing),
        "matched": len(matched),
        "missing": missing[:25],
        "expected_samples": sorted(db_meta.keys())[:25],
    }

    # 服务端日志里也给一条（日志可以带绝对路径），便于 ssh 到服务器时确认注释是否生效
    if missing:
        shown = ", ".join(missing[:10])
        if len(missing) > 10:
            shown += " ..."
        logger.info(
            "annotation: %d/%d reference leaves matched from %s; not found: %s",
            len(matched),
            len(matched) + len(missing),
            source or "metadata.tsv (missing)",
            shown,
        )
    elif matched:
        logger.info("annotation: all %d reference leaves matched from %s", len(matched), source)

    return metadata, annotation_info


def build_result_payload(
    result: dict[str, Any],
    user_samples: Optional[list[dict[str, Any]]] = None,
    user_annotation: Optional[dict[str, str]] = None,
    sample_name: str = "",
) -> dict[str, Any]:
    """
    结果 + 前端需要的 metadata（key 与 newick 叶名一致）+ 注释诊断。

    pipeline 返回的 work_dir / treefile / alignment 是服务器绝对路径，
    这里统一换成 work/<job_id>/... 的相对写法再回传。
    """
    payload = dict(result)
    payload.pop("metadata", None)
    for key in ("work_dir", "treefile", "alignment"):
        if isinstance(payload.get(key), str) and payload[key]:
            payload[key] = public_path(payload[key])
    metadata, annotation_info = build_metadata(
        result, user_samples, user_annotation, sample_name
    )
    payload["metadata"] = metadata
    payload["annotation"] = annotation_info

    # 参考基因组 accession：Summary 面板展示用；清单里没有该物种时为空串
    ref_accession = detect_ref_accession(str(result.get("species") or ""))
    if ref_accession:
        payload["ref_accession"] = ref_accession

    # 多物种批量：每棵树各自带一份 metadata / 注释诊断 / 参考 accession，
    # 建树页切页签时直接换用，不需要前端再拼。
    trees = payload.get("trees")
    if isinstance(trees, list) and trees:
        built_trees: list[dict[str, Any]] = []
        for tree in trees:
            if not isinstance(tree, dict):
                continue
            tree_payload = dict(tree)
            tree_payload.pop("metadata", None)
            for key in ("work_dir", "treefile", "alignment"):
                if isinstance(tree_payload.get(key), str) and tree_payload[key]:
                    tree_payload[key] = public_path(tree_payload[key])
            tree_metadata, tree_info = build_metadata(
                tree_payload, user_samples, user_annotation, sample_name
            )
            tree_payload["metadata"] = tree_metadata
            tree_payload["annotation"] = tree_info
            tree_ref = detect_ref_accession(str(tree_payload.get("species") or ""))
            if tree_ref:
                tree_payload["ref_accession"] = tree_ref
            built_trees.append(tree_payload)
        if built_trees:
            payload["trees"] = built_trees
    return payload
