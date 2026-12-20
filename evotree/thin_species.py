#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
thin_species.py —— 参考基因组抽稀（离线脚本，不参与 Web 服务）

用途
    db/species/<species>/snippy_samples/ 下的样本数量超过阈值（默认 50）时，
    按 SNP 距离把“进化距离过近”的样本聚成一簇，每簇只保留少量有代表性的样本
    （优先覆盖不同的 country / host），其余样本连同 snippy 比对结果都不复制到输出目录。

输入 / 输出
    输入：<db>/species/<species>/
          ├── ref/ref.fa
          ├── metadata.tsv（可选，sample / country / host）
          └── snippy_samples/<accession>/{<accession>.aligned.fa, <accession>.vcf}
    输出：<out>/<species>/                  只保存确实发生抽稀的物种
          <out>/thinning_report.tsv         每个物种一行汇总
          <out>/thinning_removed.tsv        每个被删除样本一行，便于复核

    <db>/species 只读，脚本不会修改或删除其中任何文件；
    “删除”= 不复制到 <out>，原数据库保持完整。

距离口径
    直接读每个样本的 VCF（相对同一个参考基因组），把 VCF 里没有出现的位点
    视为与参考一致，于是：
        距离 = 两个样本变异位点的对称差 + 同一位点 ALT 不同的个数
    单位是 SNP 个数。覆盖度低的样本距离不可靠（缺失位点会被当作与参考一致），
    建议先用 --dry-run 看聚类结果，必要时调整 --snp-threshold。
    前提：同一物种下所有 VCF 必须由同一个参考基因组、同一套 snippy 参数产生。

抽稀规则
    1) 可用样本数 <= --max：跳过该物种，不产生输出目录；
    2) 先按 --snp-threshold（默认 20 SNP）做完全链接聚类；
       如果簇数仍 > --max，则自动抬高阈值到“簇数刚好 <= --max”的最小距离；
    3) 每簇先选 1 个代表（优先覆盖尚未覆盖的 country/host，其次选簇内中心样本）；
    4) 还有预算时，按“新增 country/host 覆盖 > 与已选样本的距离”补充，
       每簇最多 --max-per-cluster 个（默认 3）；
    5) 至少保留 --min-keep 个（默认 2，snippy-core 建树的最低要求）。

用法
    # 先看会删哪些，不写任何文件
    python thin_species.py --db db --max 50 --dry-run

    # 正式输出到 db/species_2
    python thin_species.py --db db --out db/species_2 --max 50

    # 只处理指定物种，并覆盖已有输出
    python thin_species.py --db db --species Escherichia_coli --force

注意
    生成的 species_2 只有“被抽稀过的物种”；未抽稀的物种不在其中。
    若要把它作为 EvoTree 的实际数据库，需要让 <db>/species 指向抽稀结果，
    并重新执行：mash sketch -f -o db/refs.msh db/species/*/ref/ref.fa
"""

from __future__ import annotations

import argparse
import shutil
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

# 复用主工具的注释解析（列名别名 / 国家归一化 / 宽松匹配），避免两套规则
try:
    from annotations import (
        _METADATA_COLUMN_ALIASES,
        _name_variants,
        _split_metadata_line,
        lookup_sample_annotation,
        parse_metadata_file,
    )
except ImportError:  # python -m evotree.thin_species
    from .annotations import (  # type: ignore[no-redef]
        _METADATA_COLUMN_ALIASES,
        _name_variants,
        _split_metadata_line,
        lookup_sample_annotation,
        parse_metadata_file,
    )

METADATA_FILENAMES = ("metadata.tsv", "metadata.txt", "metadata.csv")
UNKNOWN = "Unknown"


@dataclass
class Sample:
    """一个历史样本。variants 的 key 是 (contig 编号 << 32 | 位置)，value 是 ALT。"""

    name: str
    path: Path
    country: str = UNKNOWN
    host: str = UNKNOWN
    variants: dict[int, str] = field(default_factory=dict)
    cluster: int = -1
    distance_to_kept: Optional[int] = None
    nearest_kept: str = ""
    reason: str = ""


# ---------------------------------------------------------------------------
# 样本与注释
# ---------------------------------------------------------------------------


def list_samples(species_dir: Path) -> tuple[list[Sample], list[str]]:
    """
    列出可用样本：目录下同时存在 *.aligned.fa 与 *.vcf。

    snippy 的其它输出文件（bam / gff / tab …）不参与判断，复制时原样带走。
    """
    root = species_dir / "snippy_samples"
    usable: list[Sample] = []
    unusable: list[str] = []
    if not root.is_dir():
        return usable, unusable

    for child in sorted(root.iterdir(), key=lambda item: item.name):
        if not child.is_dir():
            continue
        has_alignment = any(child.glob("*.aligned.fa"))
        has_vcf = any(child.glob("*.vcf"))
        if has_alignment and has_vcf:
            usable.append(Sample(name=child.name, path=child))
        else:
            unusable.append(child.name)
    return usable, unusable


def _pick_vcf(sample: Sample) -> Optional[Path]:
    """优先 <accession>.vcf，其次目录里排序后的第一个 *.vcf。"""
    direct = sample.path / f"{sample.name}.vcf"
    if direct.is_file():
        return direct
    files = sorted(sample.path.glob("*.vcf"))
    return files[0] if files else None


def annotate_samples(samples: list[Sample], species_dir: Path, species: str) -> None:
    """从 <species>/metadata.tsv 读取 country / host；读不到就保持 Unknown。"""
    table: dict[str, dict[str, str]] = {}
    for filename in METADATA_FILENAMES:
        path = species_dir / filename
        if path.is_file():
            table = parse_metadata_file(path, species)
            break

    for sample in samples:
        entry = lookup_sample_annotation(table, sample.name) or {}
        sample.country = entry.get("Country") or UNKNOWN
        sample.host = entry.get("Host") or UNKNOWN


# ---------------------------------------------------------------------------
# VCF -> SNP 距离
# ---------------------------------------------------------------------------


def parse_vcf(path: Path, chrom_ids: dict[str, int]) -> dict[int, str]:
    """
    解析 VCF，返回 {位置编码: ALT}。

    - 位置编码 = (contig 编号 << 32) | POS，避免不同 contig 的同名位置冲突；
    - 多等位取第一个 ALT；符号变异（<DEL> 等）与 . / * 跳过；
    - 解析失败的行直接忽略，不因单个坏行中断整个物种。
    """
    variants: dict[int, str] = {}
    try:
        handle = path.open("r", encoding="utf-8", errors="replace")
    except OSError:
        return variants

    with handle:
        for line in handle:
            if not line or line.startswith("#"):
                continue
            fields = line.rstrip("\n").split("\t")
            if len(fields) < 5:
                fields = line.split()
            if len(fields) < 5:
                continue
            chrom, pos_text, alt_text = fields[0], fields[1], fields[4]
            if not pos_text.isdigit():
                continue
            alt = alt_text.split(",")[0].strip()
            if not alt or alt in {".", "*"} or alt.startswith("<"):
                continue
            chrom_index = chrom_ids.setdefault(chrom, len(chrom_ids))
            variants[(chrom_index << 32) | int(pos_text)] = alt
    return variants


def snp_distance(left: dict[int, str], right: dict[int, str]) -> int:
    """
    两个样本的 SNP 距离（VCF 未出现的位点视为与参考一致）。

    先按样本大小交换，只遍历较小的字典：
        对称差 = |A| + |B| - 2 * 交集
        共享位点里 ALT 不同再加 1
    """
    if len(left) > len(right):
        left, right = right, left
    shared = 0
    different = 0
    for key, alt in left.items():
        other = right.get(key)
        if other is None:
            continue
        shared += 1
        if other != alt:
            different += 1
    return different + len(left) + len(right) - 2 * shared


def build_distance_matrix(samples: list[Sample], verbose: bool = True) -> list[list[int]]:
    """两两计算 SNP 距离，返回 n x n 的对称矩阵。"""
    total = len(samples)
    chrom_ids: dict[str, int] = {}
    for index, sample in enumerate(samples, start=1):
        vcf = _pick_vcf(sample)
        if vcf is not None:
            sample.variants = parse_vcf(vcf, chrom_ids)
        if verbose and (index == 1 or index % 20 == 0 or index == total):
            print(f"    parsed VCF {index}/{total} …")

    matrix = [[0] * total for _ in range(total)]
    for i in range(total):
        left = samples[i].variants
        for j in range(i + 1, total):
            distance = snp_distance(left, samples[j].variants)
            matrix[i][j] = distance
            matrix[j][i] = distance
    return matrix


# ---------------------------------------------------------------------------
# 聚类与代表选择
# ---------------------------------------------------------------------------


def clusters_at(dist: list[list[int]], threshold: int) -> list[list[int]]:
    """
    完全链接聚类：只有两个簇的“最远样本对”距离 <= threshold 时才合并。

    与单链接相比不会出现链式合并，保证最终每个簇内任意两个样本的距离都
    <= threshold，删除的样本确实与保留代表“距离过近”。
    """
    total = len(dist)
    clusters: list[list[int]] = [[index] for index in range(total)]

    while True:
        best_pair: Optional[tuple[int, int]] = None
        best_distance = -1
        count = len(clusters)
        for left in range(count):
            left_members = clusters[left]
            for right in range(left + 1, count):
                right_members = clusters[right]
                farthest = max(
                    dist[a][b] for a in left_members for b in right_members
                )
                if farthest > threshold:
                    continue
                if best_pair is None or farthest < best_distance:
                    best_distance = farthest
                    best_pair = (left, right)
        if best_pair is None:
            break
        left, right = best_pair
        clusters[left] = clusters[left] + clusters[right]
        del clusters[right]

    return clusters


def choose_threshold(
    dist: list[list[int]], initial: int, max_keep: int
) -> tuple[int, list[list[int]]]:
    """
    返回 (最终阈值, 对应簇)。

    初始阈值下簇数已经 <= max_keep 时不再抬高阈值，避免过度合并；
    否则二分查找“簇数刚好 <= max_keep”的最小距离。
    """
    groups = clusters_at(dist, initial)
    if len(groups) <= max_keep:
        return initial, groups

    values = sorted(
        {
            dist[i][j]
            for i in range(len(dist))
            for j in range(i + 1, len(dist))
            if dist[i][j] > initial
        }
    )
    if not values:
        return initial, groups

    low, high = 0, len(values) - 1
    best_threshold = values[-1]
    best_groups = clusters_at(dist, best_threshold)
    while low <= high:
        middle = (low + high) // 2
        candidate = clusters_at(dist, values[middle])
        if len(candidate) <= max_keep:
            best_threshold = values[middle]
            best_groups = candidate
            high = middle - 1
        else:
            low = middle + 1
    return best_threshold, best_groups


def _cluster_center(
    members: list[int], dist: list[list[int]]
) -> dict[int, int]:
    """每个样本到簇内其它样本的距离和，用于找簇内中心（越小越中心）。"""
    return {
        member: sum(dist[member][other] for other in members if other != member)
        for member in members
    }


def select_representatives(
    samples: list[Sample],
    groups: list[list[int]],
    dist: list[list[int]],
    threshold: int,
    max_keep: int,
    max_per_cluster: int,
    min_keep: int,
) -> list[int]:
    """
    在每个簇里挑选代表，返回被保留样本的下标列表。

    规则：
        1) 每簇至少 1 个，优先选能新增 (country, host) 组合的成员，
           同等条件下选国家/宿主更稀有、在簇内更居中的样本；
        2) 剩余名额按“新增覆盖优先、距离已选样本更远优先”补充，
           每簇最多 max_per_cluster 个；
        3) 纯重复样本（无新增覆盖且距离已选样本 < threshold）不再补充；
        4) 最后保证至少 min_keep 个。
    """
    country_count = Counter(sample.country for sample in samples)
    host_count = Counter(sample.host for sample in samples)

    centers = {cid: _cluster_center(members, dist) for cid, members in enumerate(groups)}
    for cid, members in enumerate(groups):
        for index in members:
            samples[index].cluster = cid
    covered_pairs: set[tuple[str, str]] = set()
    covered_countries: set[str] = set()
    covered_hosts: set[str] = set()
    selected: list[int] = []
    per_cluster: Counter[int] = Counter()

    # 大簇优先处理：同样的覆盖，大簇更值得先占名额
    ordered = sorted(
        range(len(groups)),
        key=lambda cid: (-len(groups[cid]), samples[min(groups[cid])].name),
    )

    for cid in ordered:
        members = groups[cid]
        center = centers[cid]
        best_index: Optional[int] = None
        best_score: Optional[tuple[int, int, int, int]] = None
        for index in sorted(members, key=lambda item: samples[item].name):
            sample = samples[index]
            score = (
                0 if (sample.country, sample.host) in covered_pairs else 1,
                -country_count[sample.country],
                -host_count[sample.host],
                -center[index],
            )
            if best_score is None or score > best_score:
                best_index, best_score = index, score
        if best_index is None:
            continue
        sample = samples[best_index]
        selected.append(best_index)
        per_cluster[cid] += 1
        covered_pairs.add((sample.country, sample.host))
        covered_countries.add(sample.country)
        covered_hosts.add(sample.host)
        sample.reason = "cluster representative"

    # 补充代表：优先新增国家/宿主覆盖，其次与已选样本距离更远
    while len(selected) < max_keep:
        selected_set = set(selected)
        best_index = None
        best_score = None
        best_cluster = -1
        for cid, members in enumerate(groups):
            if per_cluster[cid] >= max_per_cluster:
                continue
            for index in sorted(members, key=lambda item: samples[item].name):
                if index in selected_set:
                    continue
                sample = samples[index]
                new_pair = (sample.country, sample.host) not in covered_pairs
                new_country = sample.country not in covered_countries
                new_host = sample.host not in covered_hosts
                nearest = min(dist[index][other] for other in selected) if selected else 0
                # 既没有新增覆盖、又和已选样本挨得很近：没有补充价值
                if not (new_pair or new_country or new_host) and nearest < threshold:
                    continue
                score = (int(new_pair), int(new_country), int(new_host), nearest)
                if best_score is None or score > best_score:
                    best_index, best_score, best_cluster = index, score, cid
        if best_index is None:
            break
        sample = samples[best_index]
        selected.append(best_index)
        per_cluster[best_cluster] += 1
        covered_pairs.add((sample.country, sample.host))
        covered_countries.add(sample.country)
        covered_hosts.add(sample.host)
        sample.reason = "coverage/diversity"

    # 最低保留数：极端情况下（只有 1 簇且 max_per_cluster=1）也要凑够 2 个
    if len(selected) < min_keep:
        selected_set = set(selected)
        remaining = [index for index in range(len(samples)) if index not in selected_set]
        remaining.sort(key=lambda item: (-min(
            (dist[item][other] for other in selected), default=0
        ), samples[item].name))
        for index in remaining:
            if len(selected) >= min_keep:
                break
            sample = samples[index]
            selected.append(index)
            sample.reason = "minimum keep"

    # 簇数正好等于上限时，每簇只能留 1 个；用局部搜索换掉代表，
    # 在不丢失谱系的前提下尽量多覆盖国家 / 宿主。
    if len(groups) == max_keep and len(selected) == len(groups):
        rep_by_cluster = {samples[index].cluster: index for index in selected}

        def coverage(indices: list[int]) -> tuple[int, int, int, int]:
            countries = {samples[index].country for index in indices}
            hosts = {samples[index].host for index in indices}
            pairs = {(samples[index].country, samples[index].host) for index in indices}
            centrality = sum(centers[samples[index].cluster][index] for index in indices)
            return (len(countries), len(hosts), len(pairs), -centrality)

        for _ in range(200):
            current_score = coverage(selected)
            best_index = None
            best_score = current_score
            best_cluster = -1
            for cid, members in enumerate(groups):
                current = rep_by_cluster[cid]
                for alternative in members:
                    if alternative == current:
                        continue
                    trial = [
                        alternative if samples[index].cluster == cid else index
                        for index in selected
                    ]
                    score = coverage(trial)
                    if score > best_score:
                        best_index, best_score, best_cluster = alternative, score, cid
            if best_index is None:
                break
            old = rep_by_cluster[best_cluster]
            selected[selected.index(old)] = best_index
            rep_by_cluster[best_cluster] = best_index
            samples[best_index].reason = "cluster representative"

    return selected


def mark_removed(
    samples: list[Sample],
    selected: list[int],
    dist: list[list[int]],
) -> None:
    """给未保留样本记录所属簇、最近保留样本及距离，写报告时使用。"""
    selected_set = set(selected)
    for index, sample in enumerate(samples):
        if index in selected_set:
            continue
        if selected:
            nearest = min(selected, key=lambda other: (dist[index][other], samples[other].name))
            sample.nearest_kept = samples[nearest].name
            sample.distance_to_kept = dist[index][nearest]
        sample.reason = "redundant / near-duplicate"


# ---------------------------------------------------------------------------
# 输出
# ---------------------------------------------------------------------------


def copy_species(source: Path, destination: Path, kept_names: list[str], force: bool) -> None:
    """
    复制物种目录，但 snippy_samples 只带走保留的样本。

    其它内容（ref/、metadata.tsv、将来可能新增的文件）原样复制，
    保证输出目录仍然是一个完整的 EvoTree 物种目录。
    """
    if destination.exists():
        if not force:
            raise RuntimeError(
                f"output directory already exists: {destination} (use --force to overwrite)"
            )
        shutil.rmtree(destination)
    destination.mkdir(parents=True)

    for entry in sorted(source.iterdir(), key=lambda item: item.name):
        if entry.name == "snippy_samples":
            target = destination / "snippy_samples"
            target.mkdir()
            for name in kept_names:
                shutil.copytree(entry / name, target / name)
        elif entry.is_dir():
            shutil.copytree(entry, destination / entry.name)
        else:
            shutil.copy2(entry, destination / entry.name)


def filter_metadata(source: Path, destination: Path, kept_names: list[str]) -> tuple[int, int]:
    """
    把输出目录里的 metadata 过滤成只含保留样本。

    保留原表头、列顺序、分隔符与注释行，只删掉不再存在的样本行；
    返回 (过滤前数据行数, 过滤后数据行数)。
    """
    metadata_path: Optional[Path] = None
    for filename in METADATA_FILENAMES:
        candidate = source / filename
        if candidate.is_file():
            metadata_path = candidate
            break
    if metadata_path is None:
        return 0, 0

    try:
        lines = metadata_path.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeDecodeError):
        return 0, 0

    kept_variants: set[str] = set()
    for name in kept_names:
        kept_variants.update(_name_variants(name))

    column_map: dict[str, int] = {"sample": 0, "country": 1, "host": 2}
    output: list[str] = []
    seen_data = False
    before = 0
    after = 0

    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            output.append(line)
            continue

        fields = _split_metadata_line(stripped)
        if not fields:
            continue

        if not seen_data:
            aliases = [
                _METADATA_COLUMN_ALIASES.get(field.strip().lower()) for field in fields
            ]
            mapped = [alias for alias in aliases if alias]
            if len(mapped) >= 2 and ("sample" in mapped or "accession" in mapped):
                column_map = {}
                for index, alias in enumerate(aliases):
                    if alias:
                        column_map.setdefault(alias, index)
                output.append(line)
                seen_data = True
                continue
            # 没有表头时第一行就是数据，后续不再做表头判断
            seen_data = True

        before += 1
        values: list[str] = []
        for key in ("sample", "accession"):
            index = column_map.get(key)
            if index is not None and index < len(fields):
                values.append(fields[index])
        matched = any(
            variant in kept_variants
            for value in values
            for variant in _name_variants(value)
        )
        if matched:
            output.append(line)
            after += 1

    (destination / metadata_path.name).write_text(
        "\n".join(output) + "\n", encoding="utf-8"
    )
    return before, after


def write_reports(out_root: Path, rows: list[dict[str, str]], removed: list[dict[str, str]]) -> None:
    """写两份 TSV：物种汇总 + 删除明细。"""
    report_path = out_root / "thinning_report.tsv"
    header = [
        "species",
        "samples_before",
        "usable_before",
        "unusable",
        "samples_after",
        "removed",
        "snp_threshold",
        "clusters",
        "countries_before",
        "countries_after",
        "hosts_before",
        "hosts_after",
    ]
    with report_path.open("w", encoding="utf-8", newline="") as handle:
        handle.write("\t".join(header) + "\n")
        for row in rows:
            handle.write("\t".join(row.get(key, "") for key in header) + "\n")

    removed_path = out_root / "thinning_removed.tsv"
    removed_header = [
        "species",
        "accession",
        "country",
        "host",
        "cluster",
        "nearest_kept",
        "distance_snp",
        "reason",
    ]
    with removed_path.open("w", encoding="utf-8", newline="") as handle:
        handle.write("\t".join(removed_header) + "\n")
        for row in removed:
            handle.write("\t".join(row.get(key, "") for key in removed_header) + "\n")


# ---------------------------------------------------------------------------
# 单个物种
# ---------------------------------------------------------------------------


def process_species(
    species_dir: Path,
    out_root: Path,
    args: argparse.Namespace,
) -> Optional[dict[str, object]]:
    """返回该物种的汇总信息；不需要抽稀时返回 None。"""
    species = species_dir.name
    samples, unusable = list_samples(species_dir)
    usable_count = len(samples)
    if usable_count <= args.max:
        print(f"[{species}] {usable_count} usable sample(s) <= {args.max}, skipped")
        return None

    print(f"[{species}] {usable_count} usable sample(s) > {args.max}, thinning …")
    annotate_samples(samples, species_dir, species)
    dist = build_distance_matrix(samples)

    threshold, groups = choose_threshold(dist, args.snp_threshold, args.max)
    selected = select_representatives(
        samples,
        groups,
        dist,
        threshold,
        max_keep=args.max,
        max_per_cluster=args.max_per_cluster,
        min_keep=args.min_keep,
    )
    mark_removed(samples, selected, dist)

    kept_names = [samples[index].name for index in sorted(selected, key=lambda i: samples[i].name)]
    all_before = [sample.name for sample in samples] + unusable

    countries_before = len({sample.country for sample in samples})
    hosts_before = len({sample.host for sample in samples})
    countries_after = len({samples[index].country for index in selected})
    hosts_after = len({samples[index].host for index in selected})

    print(
        f"[{species}] threshold={threshold} SNP, clusters={len(groups)}, "
        f"keep={len(kept_names)}/{usable_count}, countries={countries_before}->{countries_after}, "
        f"hosts={hosts_before}->{hosts_after}"
    )
    if args.dry_run:
        print(f"[{species}] dry-run: would keep {len(kept_names)} sample(s), nothing written")
    else:
        destination = out_root / species
        copy_species(species_dir, destination, kept_names, force=args.force)
        metadata_before, metadata_after = filter_metadata(species_dir, destination, kept_names)
        if metadata_before:
            print(f"[{species}] metadata rows: {metadata_before} -> {metadata_after}")
        print(f"[{species}] written to {destination}")

    removed_rows = []
    for sample in samples:
        if sample.name in kept_names:
            continue
        removed_rows.append(
            {
                "species": species,
                "accession": sample.name,
                "country": sample.country,
                "host": sample.host,
                "cluster": str(sample.cluster),
                "nearest_kept": sample.nearest_kept,
                "distance_snp": "" if sample.distance_to_kept is None else str(sample.distance_to_kept),
                "reason": sample.reason,
            }
        )
    for name in unusable:
        removed_rows.append(
            {
                "species": species,
                "accession": name,
                "country": UNKNOWN,
                "host": UNKNOWN,
                "cluster": "",
                "nearest_kept": "",
                "distance_snp": "",
                "reason": "unusable (missing aligned.fa or vcf)",
            }
        )

    return {
        "report": {
            "species": species,
            "samples_before": str(len(all_before)),
            "usable_before": str(usable_count),
            "unusable": str(len(unusable)),
            "samples_after": str(len(kept_names)),
            "removed": str(len(all_before) - len(kept_names)),
            "snp_threshold": str(threshold),
            "clusters": str(len(groups)),
            "countries_before": str(countries_before),
            "countries_after": str(countries_after),
            "hosts_before": str(hosts_before),
            "hosts_after": str(hosts_after),
        },
        "removed": removed_rows,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Thin per-species reference genomes: drop near-duplicate samples while "
            "maximizing country/host coverage."
        )
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=Path(__file__).resolve().parent / "db",
        help="database root that contains species/ (default: evotree/db)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="output root (default: <db>/species_2); only thinned species are written",
    )
    parser.add_argument("--max", type=int, default=50, help="keep at most N samples per species")
    parser.add_argument(
        "--snp-threshold",
        type=int,
        default=20,
        help="initial SNP distance treated as 'too close' (default: 20)",
    )
    parser.add_argument(
        "--max-per-cluster",
        type=int,
        default=3,
        help="upper bound of representatives from one cluster (default: 3)",
    )
    parser.add_argument(
        "--min-keep",
        type=int,
        default=2,
        help="always keep at least N samples (default: 2)",
    )
    parser.add_argument(
        "--species",
        action="append",
        default=None,
        help="only process these species (repeatable)",
    )
    parser.add_argument("--dry-run", action="store_true", help="print the plan without writing files")
    parser.add_argument("--force", action="store_true", help="overwrite an existing output species directory")
    args = parser.parse_args(argv)

    args.max = max(2, args.max)
    args.max_per_cluster = max(1, args.max_per_cluster)
    args.min_keep = max(1, min(args.min_keep, args.max))
    if args.out is None:
        args.out = args.db / "species_2"
    return args


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    species_root = (args.db / "species").resolve()
    if not species_root.is_dir():
        print(f"species directory not found: {species_root}", file=sys.stderr)
        return 2

    out_root = args.out.resolve()
    # 防止把输出写进输入目录（--out db/species 且 --force 会先删源目录）
    if out_root == species_root or species_root in out_root.parents:
        print(
            f"refusing to write inside the input database: {out_root} (choose a sibling directory)",
            file=sys.stderr,
        )
        return 2

    wanted = set(args.species or [])
    processed: list[dict[str, object]] = []
    for species_dir in sorted(species_root.iterdir(), key=lambda item: item.name):
        if not species_dir.is_dir():
            continue
        if wanted and species_dir.name not in wanted:
            continue
        try:
            result = process_species(species_dir, out_root, args)
        except RuntimeError as exc:
            print(f"[{species_dir.name}] {exc}", file=sys.stderr)
            return 1
        if result is not None:
            processed.append(result)

    if not processed:
        print("nothing to thin; no output directory was created")
        return 0

    if args.dry_run:
        print(f"dry-run finished: {len(processed)} species would be written to {out_root}")
        return 0

    out_root.mkdir(parents=True, exist_ok=True)
    write_reports(
        out_root,
        [item["report"] for item in processed],  # type: ignore[list-item]
        [row for item in processed for row in item["removed"]],  # type: ignore[misc]
    )
    print(f"done: {len(processed)} species written to {out_root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
