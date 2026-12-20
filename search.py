import os
import re
import warnings
from typing import List, Dict, Any, Union
from sqlalchemy import create_engine, MetaData, Table, select, func, and_, or_

from config import ALLOWED_JOIN_TABLES, QUERY_MAX_EXECUTION_MS

class Searcher:
    """支持单表及多表 JOIN 的动态查询器"""

    def __init__(self, engine, main_table: str, schema: str = "lsmicro"):
        self.engine = engine
        self.metadata = MetaData()
        self.main_table = Table(main_table, self.metadata, autoload_with=engine, schema=schema, extend_existing=True)
        self._tables = {main_table: self.main_table}  # 存储所有用到的 Table 对象

    def _get_table(self, table_name: str) -> Table:
        """
        获取或反射表对象。

        只允许主表和白名单（config.ALLOWED_JOIN_TABLES）里的表：
        joins[].table 与 "table.column" 形式的字段都走这里，未列入白名单
        的表直接拒绝，避免通过联表反射读取 schema 中的其它表。
        """
        if table_name not in self._tables and table_name != self.main_table.name:
            if table_name not in ALLOWED_JOIN_TABLES:
                raise ValueError(f"Table '{table_name}' is not allowed in joins")
        if table_name not in self._tables:
            self._tables[table_name] = Table(table_name, self.metadata, autoload_with=self.engine, extend_existing=True)
        return self._tables[table_name]

    def _resolve_column(self, field: str):
        """
        解析字段名，支持格式: "col", "table.col"
        返回 (table_obj, column_obj) 或直接 column_obj（如果是单表且字段存在）
        """
        if '.' in field:
            table_name, col_name = field.split('.', 1)
            table = self._get_table(table_name)
            if col_name not in table.c:
                raise ValueError(f"Table {table_name} has no column {col_name}")
            return table.c[col_name]
        else:
            # 先尝试在主表中查找
            if field in self.main_table.c:
                return self.main_table.c[field]
            # 若主表没有，再在所有已加入的表中查找（避免歧义，有歧义时报错）
            found = []
            for t in self._tables.values():
                if field in t.c:
                    found.append(t)
            if len(found) == 0:
                raise ValueError(f"Column '{field}' does not exist in any table in use")
            if len(found) > 1:
                raise ValueError(f"Column '{field}' exists in multiple tables; qualify it as 'table.column'")
            return found[0].c[field]

    _JOIN_ON_RE = re.compile(
        r"^([A-Za-z_][A-Za-z0-9_]*)\s*\.\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*"
        r"([A-Za-z_][A-Za-z0-9_]*)\s*\.\s*([A-Za-z_][A-Za-z0-9_]*)$"
    )

    def _parse_join_on(self, on_condition):
        """
        解析 JOIN 的 on 条件，防止 SQL 注入。

        只接受两种形式：
          1. SQLAlchemy 表达式对象（直接返回）；
          2. 形如 "table1.col = table2.col" 的字符串，解析为等值表达式。

        其它任意 SQL 片段一律抛出 ValueError。
        """
        if not isinstance(on_condition, str):
            return on_condition
        m = self._JOIN_ON_RE.match(on_condition.strip())
        if not m:
            raise ValueError(
                f"Invalid JOIN on condition: {on_condition!r}; "
                "only the 'table1.col = table2.col' form is supported"
            )
        left_table, left_col, right_table, right_col = m.groups()
        return (
            self._resolve_column(f"{left_table}.{left_col}")
            == self._resolve_column(f"{right_table}.{right_col}")
        )

    def _parse_select_field(self, field_expr: str):
        """
        解析 SELECT 字段表达式，支持：
        - 普通列名: 'col' 或 'table.col'
        - 聚合函数: 'COUNT(*)', 'COUNT(col)', 'SUM(col)', 'AVG(col)', 'MAX(col)', 'MIN(col)'
        - 别名: 'col AS alias' 或 'table.col AS alias'
        - 通配符: 'table.*'   (返回该表所有列的列表)
        返回值:
        如果是通配符，返回 List[ColumnElement]；否则返回单个 ColumnElement。
        """
        field_expr = field_expr.strip()
        # 1. 提取别名（如果有）
        alias_match = re.match(r'^(.+?)\s+AS\s+(\w+)$', field_expr, re.I)
        if alias_match:
            expr_str, alias = alias_match.groups()
        else:
            expr_str = field_expr
            alias = None

        # 2. 处理聚合函数 (COUNT, SUM, AVG, MAX, MIN)
        upper_expr = expr_str.upper()
        if upper_expr == 'COUNT(*)':
            col_expr = func.count()
        elif upper_expr.startswith('COUNT(') and expr_str.endswith(')'):
            inner = expr_str[6:-1].strip()
            if inner == '*':
                col_expr = func.count()
            else:
                col_expr = func.count(self._resolve_column(inner))
        elif upper_expr.startswith('SUM(') and expr_str.endswith(')'):
            inner = expr_str[4:-1].strip()
            col_expr = func.sum(self._resolve_column(inner))
        elif upper_expr.startswith('AVG(') and expr_str.endswith(')'):
            inner = expr_str[4:-1].strip()
            col_expr = func.avg(self._resolve_column(inner))
        elif upper_expr.startswith('MAX(') and expr_str.endswith(')'):
            inner = expr_str[4:-1].strip()
            col_expr = func.max(self._resolve_column(inner))
        elif upper_expr.startswith('MIN(') and expr_str.endswith(')'):
            inner = expr_str[4:-1].strip()
            col_expr = func.min(self._resolve_column(inner))
        else:
            # 3. 处理通配符 'table.*'
            if expr_str.endswith('.*'):
                table_name = expr_str[:-2]
                table_obj = self._get_table(table_name)
                # 返回该表的所有列（不应用别名，因为别名对多列无效）
                columns = list(table_obj.c)
                if alias:
                    # 如果给 table.* 指定了别名，通常没有意义，发出警告并忽略别名
                    warnings.warn(f"Ignoring alias '{alias}' for wildcard '{expr_str}'", SyntaxWarning)
                return columns   # 返回列表，调用方需展开
            # 4. 普通列
            col_expr = self._resolve_column(expr_str)

        # 5. 应用别名（仅对非通配符情况）
        if alias and not isinstance(col_expr, list):
            col_expr = col_expr.label(alias)
        return col_expr

    def _build_atomic_condition(self, cond: Dict, alias_map: Dict[str, Any] = None):
        """构建单个原子条件（非 group），返回 SQLAlchemy 表达式"""
        field = cond.get("field")
        op = cond.get("op", "=").lower()
        value = cond.get("value")

        # 获取列对象
        if alias_map and field in alias_map:
            col = alias_map[field]
        else:
            col = self._resolve_column(field)

        if op == "=":
            return col == value
        elif op == "!=":
            return col != value
        elif op == ">":
            return col > value
        elif op == "<":
            return col < value
        elif op == ">=":
            return col >= value
        elif op == "<=":
            return col <= value
        elif op == "like":
            return col.like(value)
        elif op == "in":
            if not isinstance(value, (list, tuple)):
                value = [value]
            return col.in_(value)
        elif op == "not_in":
            if not isinstance(value, (list, tuple)):
                value = [value]
            return col.notin_(value)
        else:
            raise ValueError(f"Unsupported operator: {op}")

    def _build_where_condition(self, conditions: List[Dict], alias_map: Dict[str, Any] = None):
        """
        递归构建 WHERE / HAVING 条件
        支持嵌套 group 和 connector (AND/OR)
        返回 SQLAlchemy 表达式或 None
        """
        if not conditions:
            return None

        def _build_one(cond):
            if not isinstance(cond, dict):
                raise TypeError("Condition must be a dictionary")
            if "group" in cond:
                # 处理嵌套分组
                group_list = cond["group"]
                if not group_list:
                    return None
                # 递归构建子组中的每个条件
                sub_exprs = []
                for sub_cond in group_list:
                    sub_expr = _build_one(sub_cond)
                    if sub_expr is not None:
                        sub_exprs.append(sub_expr)
                if not sub_exprs:
                    return None
                connector = cond.get("connector", "AND").upper()
                if connector == "AND":
                    return and_(*sub_exprs)
                else:
                    return or_(*sub_exprs)
            else:
                # 原子条件
                return self._build_atomic_condition(cond, alias_map)

        # 顶层条件列表，默认用 AND 连接（保持原有行为）
        top_exprs = []
        for c in conditions:
            expr = _build_one(c)
            if expr is not None:
                top_exprs.append(expr)
        if not top_exprs:
            return None
        return and_(*top_exprs)

    def search(self,
               select_fields: List[str] = None,
               joins: List[Dict] = None,
               where: List[Dict] = None,
               group_by: List[str] = None,
               having: List[Dict] = None,
               order_by: Union[str, List[str]] = None,
               page: int = 1,
               per_page: int = 20,
               max_execution_ms: int = QUERY_MAX_EXECUTION_MS) -> Dict[str, Any]:
        """
        :param joins: 联合查询配置，格式:
            [
                {"table": "address", "type": "LEFT", "on": "users.id = address.user_id"},
                {"table": "profile", "type": "INNER", "on": "users.id = profile.user_id"}
            ]
            on 条件可以是字符串（如"users.id = address.user_id"）或 SQLAlchemy 表达式对象。
        """
        # 如果有 joins，需要预先添加所有涉及的表到 _tables 中，以便 _resolve_column 能找到
        if joins:
            for j in joins:
                self._get_table(j["table"])

        # 构建 SELECT 列
        if select_fields is None or select_fields == ["*"]:
            cols = [self.main_table]
        else:
            cols = []
            for f in select_fields:
                parsed = self._parse_select_field(f)
                if isinstance(parsed, list):
                    cols.extend(parsed)
                else:
                    cols.append(parsed)
            if not cols:
                cols = [self.main_table]

        stmt = select(*cols).select_from(self.main_table)

        # 添加 JOIN
        if joins:
            for j in joins:
                join_table = self._get_table(j["table"])
                on_condition = self._parse_join_on(j["on"])
                join_type = j.get("type", "INNER").upper()
                if join_type == "LEFT":
                    stmt = stmt.outerjoin(join_table, on_condition)
                else:
                    stmt = stmt.join(join_table, on_condition)

        # WHERE
        where_clause = self._build_where_condition(where) if where else None
        if where_clause is not None:
            stmt = stmt.where(where_clause)

        # GROUP BY
        if group_by:
            group_cols = [self._resolve_column(g) for g in group_by]
            stmt = stmt.group_by(*group_cols)

        # 构建别名映射（用于 HAVING 和 ORDER BY）
        alias_map = {}
        if select_fields:
            for field_expr in select_fields:
                alias_match = re.match(r'^(.+?)\s+AS\s+(\w+)$', field_expr, re.I)
                if alias_match:
                    expr = self._parse_select_field(field_expr)
                    alias_map[alias_match.group(2)] = expr

        # HAVING
        having_clause = self._build_where_condition(having, alias_map) if having else None
        if having_clause is not None:
            stmt = stmt.having(having_clause)

        # 统计总数
        if group_by:
            count_stmt = select(func.count()).select_from(stmt.subquery())
        else:
            count_stmt = select(func.count()).select_from(self.main_table)
            if joins:
                # 如果有 JOIN，需要把 JOIN 也加入 count 查询
                for j in joins:
                    join_table = self._get_table(j["table"])
                    on_condition = self._parse_join_on(j["on"])
                    if j.get("type", "INNER").upper() == "LEFT":
                        count_stmt = count_stmt.outerjoin(join_table, on_condition)
                    else:
                        count_stmt = count_stmt.join(join_table, on_condition)
            if where_clause is not None:
                count_stmt = count_stmt.where(where_clause)

        # 公共查询超时：MySQL 执行超过上限时由服务器中止（MySQL 提示注释，其它数据库忽略）
        if max_execution_ms and max_execution_ms > 0:
            hint = f"/*+ MAX_EXECUTION_TIME({int(max_execution_ms)}) */"
            count_stmt = count_stmt.prefix_with(hint)

        with self.engine.connect() as conn:
            total = conn.execute(count_stmt).scalar() or 0

        # ORDER BY
        if order_by:
            if isinstance(order_by, str):
                order_by = [order_by]
            for order_expr in order_by:
                parts = order_expr.strip().split()
                field = parts[0]
                direction = parts[1].upper() if len(parts) > 1 else "ASC"
                if field in alias_map:
                    col = alias_map[field]
                else:
                    col = self._resolve_column(field)
                stmt = stmt.order_by(col.desc() if direction == "DESC" else col.asc())

        # 分页
        per_page = min(max(per_page, 1), 100)
        offset = (page - 1) * per_page
        stmt = stmt.limit(per_page).offset(offset)
        if max_execution_ms and max_execution_ms > 0:
            stmt = stmt.prefix_with(f"/*+ MAX_EXECUTION_TIME({int(max_execution_ms)}) */")

        with self.engine.connect() as conn:
            result = conn.execute(stmt)
            rows = [dict(row) for row in result.mappings()]

        total_pages = (total + per_page - 1) // per_page if total else 0
        return {
            "data": rows,
            "total": total,
            "page": page,
            "per_page": per_page,
            "total_pages": total_pages
        }
    

if __name__ == '__main__':
    engine = create_engine(
        os.getenv("DATABASE_URL", "mysql+pymysql://lsmicro_reader:CHANGE_ME@localhost/lsmicro")
    )
    searcher = Searcher(engine, "pathogen")

    # 简单查询
    result_1 = searcher.search(
        select_fields=["strain_id", "genome_name", "strain_taxon_id"],
        where=[{"field": "strain_taxon_id", "op": ">=", "value": 10000}],
        order_by="strain_taxon_id DESC",
        page=2,
        per_page=5
    )

    # 带分组和聚合的查询
    result_2 = searcher.search(
        select_fields=["strain_taxon_id", "COUNT(*) AS total"],
        group_by=["strain_taxon_id"],
        having=[{"field": "total", "op": ">", "value": 1000}],
        order_by="total DESC",
        page=2,
        per_page=5
    )

    result_3 = searcher.search(
        select_fields=["pathogen.strain_id AS id", "pathogen.genome_name AS name", "taxon_rank.kingdom AS kingdom"],
        joins=[
            {"table": "taxon_rank", "type": "LEFT", "on": "taxon_rank.ncbi_taxon_id=pathogen.strain_taxon_id"}
        ],
        where=[{"field": "pathogen.strain_taxon_id", "op": ">=", "value": 1000}],
        order_by="pathogen.strain_id AS id DESC",
        page=1,
        per_page=5
    )
    result_4 = searcher.search(
        select_fields=['COUNT(*) AS total_pathogen']
    )

    # 获取总数（无分组时自动 COUNT(*)，有分组时自动子查询计数）
    print(f"示例1：总记录数: {result_1['total']}, 数据: {result_1['data']}")
    print(f"示例2：总记录数: {result_2['total']}, 数据: {result_2['data']}")
    print(f"示例3：总记录数: {result_3['total']}, 数据: {result_3['data']}")
    print(f"示例4：总记录数: {result_4['total']}, 数据: {result_4['data']}")
