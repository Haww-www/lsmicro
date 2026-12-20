import pymysql

config = {
    'host': 'localhost',
    'user': 'root',
    'password': 'wjt020713',
    'database': 'apdb_temp',
    'charset': 'utf8mb4'
}

def add_dti_id_simple():
    conn = pymysql.connect(**config)
    cursor = conn.cursor()
    
    try:
        # 1. 先删除 dti_id 列（如果存在）
        try:
            cursor.execute("ALTER TABLE dti DROP COLUMN dti_id")
            print("已删除旧的 dti_id 列")
        except:
            pass
        
        # 2. 添加 dti_id 列
        print("正在添加 dti_id 列...")
        cursor.execute("ALTER TABLE dti ADD COLUMN dti_id VARCHAR(50) FIRST")
        
        # 3. 使用变量生成编号（不需要主键）
        print("正在生成编号...")
        cursor.execute("SET @row_number = 0")
        cursor.execute("""
            UPDATE dti 
            SET dti_id = CONCAT('dti_', LPAD(@row_number := @row_number + 1, 6, '0'))
        """)
        
        conn.commit()
        
        # 4. 设置约束
        print("正在设置约束...")
        cursor.execute("ALTER TABLE dti MODIFY dti_id VARCHAR(50) NOT NULL")
        
        print("✅ 完成！")
        
        # 5. 验证
        cursor.execute("SELECT dti_id FROM dti LIMIT 10")
        print("\n前10个生成的 dti_id:")
        for row in cursor.fetchall():
            print(row[0])
        
        # 6. 统计
        cursor.execute("SELECT COUNT(*) FROM dti")
        total = cursor.fetchone()[0]
        print(f"\n共更新 {total} 行数据")
        
    except Exception as e:
        print(f"❌ 错误: {e}")
        conn.rollback()
    finally:
        cursor.close()
        conn.close()

if __name__ == "__main__":
    add_dti_id_simple()