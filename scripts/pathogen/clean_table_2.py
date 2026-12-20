import os
import json
import ast
import csv
from glob import glob

def safe_get(data, *keys, default=''):
    for key in keys:
        if isinstance(data, dict):
            data = data.get(key, default)
        else:
            return default
    return data if data is not None else default

def extract_assembly_stats(assembly_stats):
    return {
        'total_sequence_length': safe_get(assembly_stats, 'total_sequence_length'),
        'total_ungapped_length': safe_get(assembly_stats, 'total_ungapped_length'),
        'number_of_contigs': safe_get(assembly_stats, 'number_of_contigs'),
        'contig_n50': safe_get(assembly_stats, 'contig_n50'),
        'contig_l50': safe_get(assembly_stats, 'contig_l50'),
        'number_of_scaffolds': safe_get(assembly_stats, 'number_of_scaffolds'),
        'scaffold_n50': safe_get(assembly_stats, 'scaffold_n50'),
        'scaffold_l50': safe_get(assembly_stats, 'scaffold_l50'),
        'number_of_component_sequences': safe_get(assembly_stats, 'number_of_component_sequences'),
        'atgc_count': safe_get(assembly_stats, 'atgc_count'),
        'gc_count': safe_get(assembly_stats, 'gc_count'),
        'gc_percent': safe_get(assembly_stats, 'gc_percent'),
        'genome_coverage': safe_get(assembly_stats, 'genome_coverage'),
    }

def extract_annotation_info(annotation_info):
    stats = safe_get(annotation_info, 'stats', 'gene_counts', default={})
    return {
        'annotation_name': safe_get(annotation_info, 'name'),
        'annotation_provider': safe_get(annotation_info, 'provider'),
        'annotation_release_date': safe_get(annotation_info, 'release_date'),
        'annotation_total_genes': safe_get(stats, 'total'),
        'annotation_prot_coding': safe_get(stats, 'protein_coding'),
        'annotation_non_coding': safe_get(stats, 'non_coding'),
        'annotation_pseudogene': safe_get(stats, 'pseudogene'),
        'annotation_method': safe_get(annotation_info, 'method'),
        'annotation_pipeline': safe_get(annotation_info, 'pipeline'),
        'annotation_software_version': safe_get(annotation_info, 'software_version'),
    }

def extract_wgs_info(wgs_info):
    return {
        'wgs_project_accession': safe_get(wgs_info, 'wgs_project_accession'),
        'wgs_master_url': safe_get(wgs_info, 'master_wgs_url'),
        'wgs_contigs_url': safe_get(wgs_info, 'wgs_contigs_url'),
    }

def extract_checkm_info(checkm_info):
    return {
        'checkm_marker_set': safe_get(checkm_info, 'checkm_marker_set'),
        'checkm_species_tax_id': safe_get(checkm_info, 'checkm_species_tax_id'),
        'checkm_rank': safe_get(checkm_info, 'checkm_marker_set_rank'),
        'checkm_version': safe_get(checkm_info, 'checkm_version'),
        'completeness': safe_get(checkm_info, 'completeness'),
        'contamination': safe_get(checkm_info, 'contamination'),
        'completeness_percentile': safe_get(checkm_info, 'completeness_percentile'),
    }

def extract_ani_info(ani_info):
    submitted_match = safe_get(ani_info, 'submitted_ani_match', default={})
    best_match = safe_get(ani_info, 'best_ani_match', default={})
    return {
        'ani_taxonomy_check_status': safe_get(ani_info, 'taxonomy_check_status'),
        'ani_match_status': safe_get(ani_info, 'match_status'),
        'ani_submitted_organism': safe_get(ani_info, 'submitted_organism'),
        'ani_submitted_species': safe_get(ani_info, 'submitted_species'),
        'ani_category': safe_get(ani_info, 'category'),
        'ani_submitted_match_assembly': safe_get(submitted_match, 'assembly'),
        'ani_submitted_match_organism': safe_get(submitted_match, 'organism_name'),
        'ani_submitted_match_category': safe_get(submitted_match, 'category'),
        'ani_submitted_match_ani': safe_get(submitted_match, 'ani'),
        'ani_submitted_match_coverage': safe_get(submitted_match, 'assembly_coverage'),
        'ani_submitted_type_coverage': safe_get(submitted_match, 'type_assembly_coverage'),
        'ani_best_match_assembly': safe_get(best_match, 'assembly'),
        'ani_best_match_organism': safe_get(best_match, 'organism_name'),
        'ani_best_match_category': safe_get(best_match, 'category'),
        'ani_best_match_ani': safe_get(best_match, 'ani'),
        'ani_best_match_coverage': safe_get(best_match, 'assembly_coverage'),
        'ani_best_match_type_coverage': safe_get(best_match, 'type_assembly_coverage'),
        'ani_comment': safe_get(ani_info, 'comment'),
    }

def extract_biosample(biosample, accession):
    if not biosample:
        return {}
    sample_name = ''
    for sid in safe_get(biosample, 'sample_ids', default=[]):
        if sid.get('label') == 'Sample name':
            sample_name = sid.get('value', '')
            break
    attrs = {attr.get('name'): attr.get('value') for attr in safe_get(biosample, 'attributes', default=[])}
    return {
        'accession': accession,
        'biosample_accession': safe_get(biosample, 'accession'),
        'biosample_last_updated': safe_get(biosample, 'last_updated'),
        'biosample_publication_date': safe_get(biosample, 'publication_date'),
        'biosample_submission_date': safe_get(biosample, 'submission_date'),
        'sample_name': sample_name,
        'description_title': safe_get(biosample, 'description', 'title'),
        'description_organism_tax_id': safe_get(biosample, 'description', 'organism', 'tax_id'),
        'description_organism_name': safe_get(biosample, 'description', 'organism', 'organism_name'),
        'owner_name': safe_get(biosample, 'owner', 'name'),
        'owner_contacts': str(safe_get(biosample, 'owner', 'contacts', default=[])),
        'models': ','.join(safe_get(biosample, 'models', default=[])),
        'package': safe_get(biosample, 'package'),
        'strain': attrs.get('strain', ''),
        'collection_date': attrs.get('collection_date', ''),
        'geo_loc_name': attrs.get('geo_loc_name', ''),
        'isolation_source': attrs.get('isolation_source', ''),
        'host': attrs.get('host', ''),
        'sample_type': attrs.get('sample_type', ''),
        'biosample_status': safe_get(biosample, 'status', 'status'),
        'biosample_status_when': safe_get(biosample, 'status', 'when'),
    }

def parse_json_file(file_path):
    with open(file_path, 'r', encoding='utf-8') as f:
        content = f.read().strip()
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        try:
            data = ast.literal_eval(content)
        except Exception as e:
            print(f"无法解析文件 {file_path}: {e}")
            return None, None

    reports = safe_get(data, 'reports', default=[])
    if not reports:
        print(f"文件 {file_path} 中没有 'reports' 字段")
        return None, None

    report = reports[0]
    accession = safe_get(report, 'accession')
    if not accession:
        print(f"文件 {file_path} 中没有 'accession' 字段")
        return None, None

    organism = safe_get(report, 'organism', default={})
    infraspecific = safe_get(organism, 'infraspecific_names', default={})
    strain = safe_get(infraspecific, 'strain')

    assembly_info = safe_get(report, 'assembly_info', default={})

    main_record = {
        'accession': accession,
        'current_accession': safe_get(report, 'current_accession'),
        'paired_accession': safe_get(report, 'paired_accession'),
        'source_database': safe_get(report, 'source_database'),
        'tax_id': safe_get(organism, 'tax_id'),
        'organism_name': safe_get(organism, 'organism_name'),
        'strain': strain,
        'assembly_level': safe_get(assembly_info, 'assembly_level'),
        'assembly_status': safe_get(assembly_info, 'assembly_status'),
        'assembly_name': safe_get(assembly_info, 'assembly_name'),
        'assembly_type': safe_get(assembly_info, 'assembly_type'),
        'bioproject_accession': safe_get(assembly_info, 'bioproject_accession'),
        'release_date': safe_get(assembly_info, 'release_date'),
        'submitter': safe_get(assembly_info, 'submitter'),
        'sequencing_tech': safe_get(assembly_info, 'sequencing_tech'),
        'assembly_method': safe_get(assembly_info, 'assembly_method'),
        'comments': safe_get(assembly_info, 'comments'),
    }

    assembly_stats = safe_get(report, 'assembly_stats', default={})
    main_record.update(extract_assembly_stats(assembly_stats))

    annotation_info = safe_get(report, 'annotation_info', default={})
    main_record.update(extract_annotation_info(annotation_info))

    wgs_info = safe_get(report, 'wgs_info', default={})
    main_record.update(extract_wgs_info(wgs_info))

    checkm_info = safe_get(report, 'checkm_info', default={})
    main_record.update(extract_checkm_info(checkm_info))

    ani_info = safe_get(report, 'average_nucleotide_identity', default={})
    main_record.update(extract_ani_info(ani_info))

    # 将所有值转为字符串，避免 None 或数字影响 CSV 写入
    main_record = {k: str(v) if v is not None else '' for k, v in main_record.items()}

    biosample = safe_get(assembly_info, 'biosample', default={})
    biosample_record = extract_biosample(biosample, accession)
    biosample_record = {k: str(v) if v is not None else '' for k, v in biosample_record.items()}

    return main_record, biosample_record

def main():
    input_dir = "D:/APDB/data/raw/amr/new"   # 请修改为实际目录
    output_dir = os.path.join(os.path.dirname(input_dir), "csv_tables")
    os.makedirs(output_dir, exist_ok=True)

    all_files = glob(os.path.join(input_dir, "*"))
    if not all_files:
        print(f"在 {input_dir} 中没有找到任何文件")
        return

    main_records = []
    biosample_records = []

    for file_path in all_files:
        if os.path.isdir(file_path):
            continue
        print(f"正在处理: {os.path.basename(file_path)}")
        main_rec, bio_rec = parse_json_file(file_path)
        if main_rec:
            main_records.append(main_rec)
        if bio_rec:
            biosample_records.append(bio_rec)

    if main_records:
        main_fieldnames = list(main_records[0].keys())
        with open(os.path.join(output_dir, "genome_main.csv"), 'w', newline='', encoding='utf-8-sig') as f:
            writer = csv.DictWriter(f, fieldnames=main_fieldnames, quoting=csv.QUOTE_ALL)
            writer.writeheader()
            writer.writerows(main_records)
        print(f"已保存 {len(main_records)} 条记录到 genome_main.csv")
    else:
        print("没有有效的组装记录可保存")

    if biosample_records:
        bio_fieldnames = list(biosample_records[0].keys())
        with open(os.path.join(output_dir, "biosample.csv"), 'w', newline='', encoding='utf-8-sig') as f:
            writer = csv.DictWriter(f, fieldnames=bio_fieldnames, quoting=csv.QUOTE_ALL)
            writer.writeheader()
            writer.writerows(biosample_records)
        print(f"已保存 {len(biosample_records)} 条记录到 biosample.csv")
    else:
        print("没有有效的 biosample 记录可保存")

if __name__ == "__main__":
    main()