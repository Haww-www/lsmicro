import requests
import glob
import os
import time

def download_genome_reports(input_dir, output_dir=None, delay=1):
    """
    从指定目录读取所有 .txt 文件（文件名即为组装号），下载对应的基因组报告并保存为 JSON 文件。

    参数:
        input_dir: 包含 .txt 文件的目录路径
        output_dir: 保存 JSON 文件的目录（默认为 input_dir 下的 'output' 文件夹）
        delay: 每次请求之间的延迟（秒），避免请求过快，默认 1 秒
    """
    if output_dir is None:
        output_dir = os.path.join(input_dir, 'output')
    os.makedirs(output_dir, exist_ok=True)

    # 获取所有 .txt 文件
    txt_files = glob.glob(os.path.join(input_dir, '*.txt'))
    if not txt_files:
        print(f"在目录 {input_dir} 中未找到任何 .txt 文件。")
        return

    for txt_file in txt_files:
        # 提取文件名（不含扩展名）作为组装号
        accession = os.path.splitext(os.path.basename(txt_file))[0]
        print(f"正在处理: {accession}")

        url = f'https://api.ncbi.nlm.nih.gov/datasets/v2/genome/accession/{accession}/dataset_report'
        try:
            response = requests.get(url, timeout=60)
            response.raise_for_status()  # 如果状态码不是 200，抛出异常

            # 保存响应内容（API 返回的 JSON 格式）
            output_file = os.path.join(output_dir, f"{accession}.json")
            with open(output_file, 'w', encoding='utf-8') as f:
                # 直接写入原始响应文本（已经是 JSON 字符串）
                f.write(response.text)

            print(f"已保存到: {output_file}")
        except requests.exceptions.RequestException as e:
            print(f"请求失败 {accession}: {e}")

        # 适当延迟，避免触发 API 限流
        time.sleep(delay)

if __name__ == "__main__":
    # 请将这里的路径替换为您的实际目录路径
    target_directory = "D:/APDB/data/raw/amr"   # 示例路径，请根据实际情况修改
    download_genome_reports(input_dir=target_directory, output_dir="D:/APDB/data/raw/amr/new", delay=0.5)   # 可调整 delay 值