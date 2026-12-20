import requests
import time
import csv
import os
from typing import List, Set, Dict, Any, Tuple
from urllib.parse import quote
from datetime import datetime


class GenomeDataDownloader:
    def __init__(self, delay: float = 0.5):
        self.base_url = 'https://www.bv-brc.org/api/genome/'
        self.headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
            'Accept-Encoding': 'gzip',
            'Accept': 'text/csv'
        }
        self.delay = delay
        self.session = requests.Session()
        self.max_limit = 10000  # 假设最大限制，可根据需要调整

    def download_host_data_paginated(self, host_name: str) -> Tuple[List[str], int, List[str]]:
        """
        分页下载特定宿主的所有基因组数据
        使用 limit(COUNT,START) 格式
        返回: (数据行列表, 总记录数, 失败记录列表)
        """
        all_lines = []
        failed_requests = []  # 记录失败的请求
        start = 0
        page_size = 1000  # 每页大小
        total_records = 0
        first_page = True

        print(f"  开始分页下载: {host_name}")

        while True:
            encoded_host = quote(host_name)
            # 构建URL: ?eq(host_name,{name})&limit({page_size},{start})
            url = f'{self.base_url}?eq(host_name,{encoded_host})&limit({page_size},{start})'

            try:
                response = self.session.get(url, headers=self.headers, timeout=60)
                response.raise_for_status()

                csv_content = response.text
                lines = csv_content.strip().split('\n')

                # 检查是否获取到数据
                if len(lines) <= 1:  # 只有表头或空数据
                    if first_page:
                        print(f"    没有找到相关数据")
                    break

                # 第一页时保存表头
                if first_page:
                    header = lines[0]
                    all_lines.append(header)
                    # 添加数据行（跳过表头）
                    data_lines = lines[1:]
                    all_lines.extend(data_lines)
                    current_count = len(data_lines)
                    print(f"    第1页 (start={start}): 获取到 {current_count} 条记录")
                    first_page = False
                else:
                    # 后续页不需要表头
                    data_lines = lines[1:]
                    all_lines.extend(data_lines)
                    current_count = len(data_lines)
                    print(f"    第{start // page_size + 1}页 (start={start}): 获取到 {current_count} 条记录")

                total_records += current_count

                # 检查是否还有更多数据
                if current_count < page_size:
                    # 返回的数据少于请求数，说明是最后一页
                    print(f"    最后一页，共 {total_records} 条记录")
                    break

                # 更新start位置，准备获取下一页
                start += page_size

                # 添加延迟，避免请求过快
                time.sleep(self.delay)

            except requests.exceptions.RequestException as e:
                error_msg = f"宿主: {host_name}, 页码: {start // page_size + 1}, URL: {url}, 错误: {str(e)}"
                print(f"    分页下载失败: {e}")
                failed_requests.append(error_msg)
                break
            except Exception as e:
                error_msg = f"宿主: {host_name}, 页码: {start // page_size + 1}, URL: {url}, 未知错误: {str(e)}"
                print(f"    分页下载失败: {e}")
                failed_requests.append(error_msg)
                break

        return all_lines, total_records, failed_requests

    def try_different_page_sizes(self, host_name: str) -> int:
        """
        尝试不同的页面大小，找出最佳值
        """
        for page_size in [100, 500, 1000, 5000, 10000]:
            try:
                encoded_host = quote(host_name)
                url = f'{self.base_url}?eq(host_name,{encoded_host})&limit({page_size},0)'

                response = self.session.get(url, headers=self.headers, timeout=30)
                if response.status_code == 200:
                    lines = response.text.strip().split('\n')
                    if len(lines) > 1:
                        print(f"    页面大小 {page_size}: 获取到 {len(lines) - 1} 条记录")
                        return page_size
            except:
                continue
        return 1000  # 默认返回1000


def analyze_host_data_distribution(downloader: GenomeDataDownloader, host_list: List[str], sample_size: int = 10):
    """
    分析宿主数据分布情况，找出数据量大的宿主
    """
    print("分析宿主数据分布...")
    host_stats = {}

    for host in host_list[:sample_size]:  # 只分析前sample_size个
        print(f"测试: {host}")
        _, count, _ = downloader.download_host_data_paginated(host)
        host_stats[host] = count
        time.sleep(1)

    return host_stats


def save_failed_requests_log(failed_requests: List[str], log_file: str):
    """
    保存失败请求日志
    """
    if failed_requests:
        with open(log_file, 'w', encoding='utf-8') as f:
            f.write("下载失败的请求记录\n")
            f.write("=" * 80 + "\n")
            f.write(f"失败总数: {len(failed_requests)}\n")
            f.write("=" * 80 + "\n\n")
            for idx, error in enumerate(failed_requests, 1):
                f.write(f"{idx}. {error}\n")
        return True
    return False


def save_no_data_hosts_log(no_data_hosts: List[str], log_file: str):
    """
    保存无数据的宿主日志
    """
    if no_data_hosts:
        with open(log_file, 'w', encoding='utf-8') as f:
            f.write("无数据的宿主列表\n")
            f.write("=" * 80 + "\n")
            f.write(f"无数据宿主总数: {len(no_data_hosts)}\n")
            f.write("=" * 80 + "\n\n")
            for idx, host in enumerate(no_data_hosts, 1):
                f.write(f"{idx}. {host}\n")
        return True
    return False


def save_partial_data_log(partial_data_hosts: List[Tuple[str, int, int]], log_file: str):
    """
    保存部分数据下载的宿主日志（预期数据量与实际数据量不符）
    """
    if partial_data_hosts:
        with open(log_file, 'w', encoding='utf-8') as f:
            f.write("部分数据下载的宿主列表（可能未完整下载）\n")
            f.write("=" * 80 + "\n")
            f.write(f"部分数据宿主总数: {len(partial_data_hosts)}\n")
            f.write("=" * 80 + "\n\n")
            for idx, (host, expected, actual) in enumerate(partial_data_hosts, 1):
                f.write(f"{idx}. 宿主: {host}\n")
                f.write(f"   预期记录数: {expected}\n")
                f.write(f"   实际记录数: {actual}\n")
                f.write(f"   差异: {expected - actual}\n\n")
        return True
    return False


def main():
    # 您的宿主名称列表
    HOST_NAMES = [
        "Bos indicus", "Lactating dairy cow", "Bos taurus", "Bovine", "beef cattle",
        "Calf", "Bison", "bison", "Beef cattle", "Chicken, Gallus gallus",
        "Gallus gallus", "Chicken", "chicken", "Gallus gallus domesticus",
        "Broiler chicken", "Broiler", "broiler", "broiler chicken", "Domestic chicken",
        "Gallus gallus (chicken)", "Gallus gallus (broiler breeder)", "Aves",
        "Gallus domesticus", "domestic chicken", "Broiler Chicken", "Broiler chickens",
        "Chickens", "Gallus gallus breed broiler", "Chichen", "egg laying hen",
        "chick", "Chick", "Layer chicken", "Gallus gallus (broiler)",
        "cattle", "Cow", "Cattle", "cow", "dairy cow", "Dairy cow", "Dairy cattle",
        "dairy cattle", "Cows", "Goat, Capra hircus", "Capra hircus",
        "Capra hircus; Xinong Saanen Dairy Goat", "San Clemente Island Goat", "goat",
        "Goat", "Capra", "Capra aegagrus hircus", "Caprine", "Goats", "Pig, Sus scrofa",
        "Sus scrofa domesticus", "Swine", "swine", "Pigs", "Sus scrofa",
        "Sus scrofa domestica", "Pig", "Wild boar", "tibetan pig", "Pig, Sus scrofa domesticus",
        "pig", "Diseased pig", "wild boar", "Pig, Sus scrofa", "porcine", "Porcine",
        "Diseased Pig", "Healthy pig", "healthy pig", "diseased pig", "Piglet", "pigs",
        "Domestic pig", "Sus scrofa (pig)", "Sus", "Sow", "Sus scrofa (wild boar)",
        "Sus scrofa scrofa", "Cow, Bos taurus/Pig, Sus scrofa", "Poultry", "poultry",
        "Sheep, Ovis aries", "Ovis aries", "sheep", "Sheep", "Ovine", "Sheep, Ovine", "Lamb"
    ]

    # 输出文件
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    output_file = f"../data/raw/genome_data_complete_{timestamp}.csv"
    stats_file = f"../data/log/download_stats_{timestamp}.csv"
    failed_requests_file = f"../data/log/failed_requests_{timestamp}.txt"
    no_data_hosts_file = f"../data/log/no_data_hosts_{timestamp}.txt"
    partial_data_file = f"../data/log/partial_data_hosts_{timestamp}.txt"

    downloader = GenomeDataDownloader(delay=0.5)
    all_data = []
    unique_genome_ids = set()
    host_stats = {}
    all_failed_requests = []  # 收集所有失败的请求
    no_data_hosts = []  # 收集无数据的宿主
    partial_data_hosts = []  # 收集可能未完整下载的宿主

    print("=" * 60)
    print(f"开始下载 {len(HOST_NAMES)} 个宿主的所有数据")
    print(f"使用分页格式: limit(COUNT,START)")
    print("=" * 60)

    for idx, host in enumerate(HOST_NAMES, 1):
        print(f"\n[{idx}/{len(HOST_NAMES)}] 处理: {host}")

        host_data, record_count, failed_requests = downloader.download_host_data_paginated(host)
        host_stats[host] = record_count

        # 收集失败请求
        if failed_requests:
            all_failed_requests.extend(failed_requests)

        # 记录无数据的宿主
        if record_count == 0:
            no_data_hosts.append(host)

        if host_data and record_count > 0:
            # 检查是否可能存在未完整下载的情况（如果API返回的数据量少于预期）
            # 这里可以根据实际API的行为调整判断逻辑
            if record_count < 25:  # 假设如果少于25条可能不完整
                partial_data_hosts.append((host, "未知", record_count))

            # 如果是第一个有数据的宿主，直接添加
            if not all_data and host_data:
                all_data = host_data
                # 提取所有genome_id用于去重
                for line in host_data[1:]:
                    if line.strip():
                        try:
                            genome_id = line.split(',')[0].strip('"')
                            unique_genome_ids.add(genome_id)
                        except:
                            pass
                print(f"  首次添加 {record_count} 条记录")
            elif host_data:
                # 后续宿主，需要去重添加
                new_records = 0
                duplicates = 0

                for line in host_data[1:]:  # 跳过表头
                    if line.strip():
                        try:
                            genome_id = line.split(',')[0].strip('"')
                            if genome_id not in unique_genome_ids:
                                unique_genome_ids.add(genome_id)
                                all_data.append(line)
                                new_records += 1
                            else:
                                duplicates += 1
                        except:
                            # 如果无法提取genome_id，直接添加
                            all_data.append(line)
                            new_records += 1

                print(f"  新增: {new_records} 条, 重复: {duplicates} 条")

        time.sleep(downloader.delay)

    # 保存最终数据
    if all_data:
        # 确保目录存在
        os.makedirs("../data/raw", exist_ok=True)
        os.makedirs("../data/log", exist_ok=True)

        with open(output_file, 'w', newline='', encoding='utf-8') as f:
            f.write('\n'.join(all_data))

        # 保存统计信息
        with open(stats_file, 'w', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            writer.writerow(['host_name', 'record_count'])
            for host, count in sorted(host_stats.items(), key=lambda x: x[1], reverse=True):
                writer.writerow([host, count])

        # 保存失败请求日志
        if save_failed_requests_log(all_failed_requests, failed_requests_file):
            print(f"\n失败请求日志已保存: {failed_requests_file}")

        # 保存无数据宿主日志
        if save_no_data_hosts_log(no_data_hosts, no_data_hosts_file):
            print(f"无数据宿主日志已保存: {no_data_hosts_file}")

        # 保存部分数据宿主日志
        if save_partial_data_log(partial_data_hosts, partial_data_file):
            print(f"部分数据宿主日志已保存: {partial_data_file}")

        print("\n" + "=" * 60)
        print("下载完成！统计信息：")
        print(f"总记录数: {len(all_data) - 1}")
        print(f"唯一基因组数: {len(unique_genome_ids)}")
        print(f"数据文件: {output_file}")
        print(f"统计文件: {stats_file}")

        # 显示失败统计
        print(f"\n失败统计:")
        print(f"失败请求总数: {len(all_failed_requests)}")
        print(f"无数据宿主总数: {len(no_data_hosts)}")
        print(f"可能未完整下载的宿主总数: {len(partial_data_hosts)}")

        # 显示数据量分布
        print("\n数据量统计:")
        hosts_with_data = {h: c for h, c in host_stats.items() if c > 0}
        hosts_no_data = {h: c for h, c in host_stats.items() if c == 0}

        print(f"有数据的宿主: {len(hosts_with_data)} 个")
        print(f"无数据的宿主: {len(hosts_no_data)} 个")

        if hosts_with_data:
            print("\n数据量最多的20个宿主:")
            sorted_hosts = sorted(hosts_with_data.items(), key=lambda x: x[1], reverse=True)
            for host, count in sorted_hosts[:20]:
                print(f"  {host[:50]}: {count} 条")
    else:
        print("未下载到任何数据")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n用户中断下载")
    except Exception as e:
        print(f"程序执行出错: {str(e)}")
        import traceback

        traceback.print_exc()