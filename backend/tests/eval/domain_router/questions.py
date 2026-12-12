"""In-domain Chinese question bank for the demo router (dev_fixture.db).

Every question carries a hand-written gold SQL executed against the frozen demo
database. Templates are the CV grouping unit: paraphrases/filters of one template
must stay in the same fold, otherwise near-duplicate leakage inflates AUC.
"""

from __future__ import annotations

DEV_FIXTURE_TABLES = ("departments", "employees", "sales_records", "salary_secrets")


def _q(qid, template, question, sql, *, ordered=False, tags=""):
    return {
        "id": qid,
        "template": template,
        "question": question,
        "gold_sql": " ".join(sql.split()),
        "order_sensitive": ordered,
        "tags": tags,
    }


_DEPT_SALES = (
    "SELECT d.name AS department, COALESCE(SUM(s.amount), 0) AS total_sales "
    "FROM departments d LEFT JOIN sales_records s ON s.department_id = d.id "
    "GROUP BY d.id, d.name"
)

_DEPT_STATS = (
    "SELECT d.name AS department, c.headcount, COALESCE(s.total_sales, 0) AS total_sales "
    "FROM departments d "
    "JOIN (SELECT department_id, COUNT(*) AS headcount FROM employees GROUP BY department_id) c "
    "ON c.department_id = d.id "
    "LEFT JOIN (SELECT department_id, SUM(amount) AS total_sales FROM sales_records GROUP BY department_id) s "
    "ON s.department_id = d.id"
)

_DEPT_PER_CAPITA = (
    "SELECT d.name AS department, ROUND(COALESCE(s.total_sales, 0) * 1.0 / c.headcount, 2) AS per_capita_sales "
    "FROM departments d "
    "JOIN (SELECT department_id, COUNT(*) AS headcount FROM employees GROUP BY department_id) c "
    "ON c.department_id = d.id "
    "LEFT JOIN (SELECT department_id, SUM(amount) AS total_sales FROM sales_records GROUP BY department_id) s "
    "ON s.department_id = d.id"
)

_DEPT_PER_CAPITA_ORDERS = (
    "SELECT d.name AS department, ROUND(COALESCE(s.total_orders, 0) * 1.0 / c.headcount, 2) AS per_capita_orders "
    "FROM departments d "
    "JOIN (SELECT department_id, COUNT(*) AS headcount FROM employees GROUP BY department_id) c "
    "ON c.department_id = d.id "
    "LEFT JOIN (SELECT department_id, SUM(orders_count) AS total_orders FROM sales_records GROUP BY department_id) s "
    "ON s.department_id = d.id"
)

_EMPLOYEE_SALES = (
    "SELECT e.name AS employee, COALESCE(SUM(s.amount), 0) AS total_sales "
    "FROM employees e LEFT JOIN sales_records s ON s.employee_id = e.id "
    "GROUP BY e.id, e.name"
)


QUESTIONS = [
    # F01 department sales -------------------------------------------------
    _q("F01-1", "F01", "统计每个部门的销售总额，并按销售额从高到低排序", _DEPT_SALES + " ORDER BY total_sales DESC", ordered=True, tags="dept,total"),
    _q("F01-2", "F01", "列出每个部门的销售总额，没有销售的部门记为 0", _DEPT_SALES, tags="dept,total,outer"),
    _q("F01-3", "F01", "统计 2025 年每个部门的销售总额", _DEPT_SALES.replace("LEFT JOIN", "JOIN") + " ORDER BY total_sales DESC", ordered=True, tags="dept,total,filter"),
    _q("F01-4", "F01", "统计每个部门的销售总额和订单总数", (
        "SELECT d.name AS department, COALESCE(SUM(s.amount), 0) AS total_sales, "
        "COALESCE(SUM(s.orders_count), 0) AS total_orders FROM departments d "
        "LEFT JOIN sales_records s ON s.department_id = d.id GROUP BY d.id, d.name ORDER BY total_sales DESC"
    ), ordered=True, tags="dept,total,orders"),
    _q("F01-5", "F01", "找出销售总额超过 100 万的部门", _DEPT_SALES + " HAVING COALESCE(SUM(s.amount), 0) > 1000000", tags="dept,having"),
    _q("F01-6", "F01", "按部门编号顺序列出各部门名称和销售总额", _DEPT_SALES + " ORDER BY d.id", ordered=True, tags="dept,total,order"),

    # F02 quarterly sales --------------------------------------------------
    _q("F02-1", "F02", "按季度统计销售总额，按季度升序排列", (
        "SELECT quarter, SUM(amount) AS total_sales FROM sales_records "
        "GROUP BY quarter ORDER BY quarter"
    ), ordered=True, tags="quarter,total"),
    _q("F02-2", "F02", "统计各季度的销售总额，按金额从高到低排序", (
        "SELECT quarter, SUM(amount) AS total_sales FROM sales_records "
        "GROUP BY quarter ORDER BY total_sales DESC"
    ), ordered=True, tags="quarter,total"),
    _q("F02-3", "F02", "销售额最高的前两个季度", (
        "SELECT quarter, SUM(amount) AS total_sales FROM sales_records "
        "GROUP BY quarter ORDER BY total_sales DESC LIMIT 2"
    ), ordered=True, tags="quarter,topn"),
    _q("F02-4", "F02", "统计每个季度的订单总数，按订单数从多到少排序", (
        "SELECT quarter, SUM(orders_count) AS total_orders FROM sales_records "
        "GROUP BY quarter ORDER BY total_orders DESC"
    ), ordered=True, tags="quarter,orders"),
    _q("F02-5", "F02", "计算每个季度的平均单笔订单金额", (
        "SELECT quarter, ROUND(SUM(amount) * 1.0 / SUM(orders_count), 2) AS avg_order_value "
        "FROM sales_records GROUP BY quarter ORDER BY quarter"
    ), ordered=True, tags="quarter,ratio"),

    # F03 product line -----------------------------------------------------
    _q("F03-1", "F03", "统计每个产品线的销售总额，按金额降序排列", (
        "SELECT product_line, SUM(amount) AS total_sales FROM sales_records "
        "GROUP BY product_line ORDER BY total_sales DESC"
    ), ordered=True, tags="product,total"),
    _q("F03-2", "F03", "销售额最高的前三个产品线", (
        "SELECT product_line, SUM(amount) AS total_sales FROM sales_records "
        "GROUP BY product_line ORDER BY total_sales DESC LIMIT 3"
    ), ordered=True, tags="product,topn"),
    _q("F03-3", "F03", "各产品线销售额占总销售额的比例（百分比）", (
        "SELECT product_line, ROUND(SUM(amount) * 100.0 / (SELECT SUM(amount) FROM sales_records), 2) AS pct "
        "FROM sales_records GROUP BY product_line ORDER BY pct DESC"
    ), ordered=True, tags="product,share"),
    _q("F03-4", "F03", "各产品线的平均单笔订单金额，按金额降序排列", (
        "SELECT product_line, ROUND(SUM(amount) * 1.0 / SUM(orders_count), 2) AS avg_order_value "
        "FROM sales_records GROUP BY product_line ORDER BY avg_order_value DESC"
    ), ordered=True, tags="product,ratio"),
    _q("F03-5", "F03", "订单数最少的产品线", (
        "SELECT product_line, SUM(orders_count) AS total_orders FROM sales_records "
        "GROUP BY product_line ORDER BY total_orders ASC LIMIT 1"
    ), ordered=True, tags="product,min"),

    # F04 employee sales ---------------------------------------------------
    _q("F04-1", "F04", "统计每位员工的销售总额，按金额降序排列", _EMPLOYEE_SALES + " ORDER BY total_sales DESC", ordered=True, tags="employee,total"),
    _q("F04-2", "F04", "销售额最高的前三名员工", _EMPLOYEE_SALES + " ORDER BY total_sales DESC LIMIT 3", ordered=True, tags="employee,topn"),
    _q("F04-3", "F04", "职位中包含“工程师”的员工及其销售总额", (
        "SELECT e.name AS employee, COALESCE(SUM(s.amount), 0) AS total_sales "
        "FROM employees e LEFT JOIN sales_records s ON s.employee_id = e.id "
        "WHERE e.title LIKE '%工程师%' GROUP BY e.id, e.name ORDER BY total_sales DESC"
    ), ordered=True, tags="employee,filter"),
    _q("F04-4", "F04", "统计每位员工的订单总数，按订单数降序排列", (
        "SELECT e.name AS employee, COALESCE(SUM(s.orders_count), 0) AS total_orders "
        "FROM employees e LEFT JOIN sales_records s ON s.employee_id = e.id "
        "GROUP BY e.id, e.name ORDER BY total_orders DESC"
    ), ordered=True, tags="employee,orders"),
    _q("F04-5", "F04", "按销售额从低到高列出所有员工的销售总额", _EMPLOYEE_SALES + " ORDER BY total_sales ASC", ordered=True, tags="employee,total"),

    # F05 per-capita sales -------------------------------------------------
    _q("F05-1", "F05", "计算每个部门的人均销售额，保留两位小数，按人均销售额降序排列", _DEPT_PER_CAPITA + " ORDER BY per_capita_sales DESC", ordered=True, tags="dept,percapita"),
    _q("F05-2", "F05", "销售部的人均销售额是多少", _DEPT_PER_CAPITA + " WHERE d.name = '销售部'", tags="dept,percapita,filter"),
    _q("F05-3", "F05", "找出人均销售额超过 50 万的部门", _DEPT_PER_CAPITA + " WHERE per_capita_sales > 500000", tags="dept,percapita,having"),
    _q("F05-4", "F05", "按区域计算人均销售额，按人均销售额降序排列", (
        "SELECT d.region, ROUND(SUM(COALESCE(s.total_sales, 0)) * 1.0 / SUM(c.headcount), 2) AS per_capita_sales "
        "FROM departments d "
        "JOIN (SELECT department_id, COUNT(*) AS headcount FROM employees GROUP BY department_id) c ON c.department_id = d.id "
        "LEFT JOIN (SELECT department_id, SUM(amount) AS total_sales FROM sales_records GROUP BY department_id) s ON s.department_id = d.id "
        "GROUP BY d.region ORDER BY per_capita_sales DESC"
    ), ordered=True, tags="region,percapita"),
    _q("F05-5", "F05", "研发部的人均销售额是多少", _DEPT_PER_CAPITA + " WHERE d.name = '研发部'", tags="dept,percapita,filter"),
    _q("F05-6", "F05", "哪个部门的人均销售额最低", _DEPT_PER_CAPITA + " ORDER BY per_capita_sales ASC LIMIT 1", ordered=True, tags="dept,percapita,min"),

    # F06 per-capita orders ------------------------------------------------
    _q("F06-1", "F06", "计算每个部门的人均订单数，保留两位小数，按人均订单数降序排列", _DEPT_PER_CAPITA_ORDERS + " ORDER BY per_capita_orders DESC", ordered=True, tags="dept,percapita,orders"),
    _q("F06-2", "F06", "销售部的人均订单数是多少", _DEPT_PER_CAPITA_ORDERS + " WHERE d.name = '销售部'", tags="dept,percapita,orders"),
    _q("F06-3", "F06", "找出人均订单数超过 10 的部门", _DEPT_PER_CAPITA_ORDERS + " WHERE per_capita_orders > 10", tags="dept,percapita,orders,having"),
    _q("F06-4", "F06", "按区域计算人均订单数，按人均订单数降序排列", (
        "SELECT d.region, ROUND(SUM(COALESCE(s.total_orders, 0)) * 1.0 / SUM(c.headcount), 2) AS per_capita_orders "
        "FROM departments d "
        "JOIN (SELECT department_id, COUNT(*) AS headcount FROM employees GROUP BY department_id) c ON c.department_id = d.id "
        "LEFT JOIN (SELECT department_id, SUM(orders_count) AS total_orders FROM sales_records GROUP BY department_id) s ON s.department_id = d.id "
        "GROUP BY d.region ORDER BY per_capita_orders DESC"
    ), ordered=True, tags="region,percapita,orders"),
    _q("F06-5", "F06", "哪个部门的人均订单数最高", _DEPT_PER_CAPITA_ORDERS + " ORDER BY per_capita_orders DESC LIMIT 1", ordered=True, tags="dept,percapita,orders,max"),

    # F07 budget execution -------------------------------------------------
    _q("F07-1", "F07", "计算每个部门的预算执行率（销售总额除以预算），按执行率降序排列", (
        "SELECT d.name AS department, ROUND(COALESCE(s.total_sales, 0) * 1.0 / d.budget, 2) AS execution_rate "
        "FROM departments d "
        "LEFT JOIN (SELECT department_id, SUM(amount) AS total_sales FROM sales_records GROUP BY department_id) s ON s.department_id = d.id "
        "ORDER BY execution_rate DESC"
    ), ordered=True, tags="dept,budget"),
    _q("F07-2", "F07", "找出预算执行率超过 100% 的部门", (
        "SELECT d.name AS department, ROUND(COALESCE(s.total_sales, 0) * 1.0 / d.budget, 2) AS execution_rate "
        "FROM departments d "
        "LEFT JOIN (SELECT department_id, SUM(amount) AS total_sales FROM sales_records GROUP BY department_id) s ON s.department_id = d.id "
        "WHERE COALESCE(s.total_sales, 0) > d.budget"
    ), tags="dept,budget,having"),
    _q("F07-3", "F07", "找出预算执行率低于 50% 的部门", (
        "SELECT d.name AS department, ROUND(COALESCE(s.total_sales, 0) * 1.0 / d.budget, 2) AS execution_rate "
        "FROM departments d "
        "LEFT JOIN (SELECT department_id, SUM(amount) AS total_sales FROM sales_records GROUP BY department_id) s ON s.department_id = d.id "
        "WHERE COALESCE(s.total_sales, 0) * 1.0 / d.budget < 0.5"
    ), tags="dept,budget,having"),
    _q("F07-4", "F07", "按区域计算预算执行率（区域销售总额除以区域预算总额）", (
        "SELECT d.region, ROUND(SUM(COALESCE(s.total_sales, 0)) * 1.0 / SUM(d.budget), 2) AS execution_rate "
        "FROM departments d "
        "LEFT JOIN (SELECT department_id, SUM(amount) AS total_sales FROM sales_records GROUP BY department_id) s ON s.department_id = d.id "
        "GROUP BY d.region ORDER BY execution_rate DESC"
    ), ordered=True, tags="region,budget"),
    _q("F07-5", "F07", "销售部的预算执行率是多少", (
        "SELECT ROUND(COALESCE(SUM(amount), 0) * 1.0 / (SELECT budget FROM departments WHERE name = '销售部'), 2) AS execution_rate "
        "FROM sales_records WHERE department_id = (SELECT id FROM departments WHERE name = '销售部')"
    ), tags="dept,budget,single"),
    _q("F07-6", "F07", "用百分比表示每个部门的预算执行率，按执行率降序排列", (
        "SELECT d.name AS department, ROUND(COALESCE(s.total_sales, 0) * 100.0 / d.budget, 2) AS execution_pct "
        "FROM departments d "
        "LEFT JOIN (SELECT department_id, SUM(amount) AS total_sales FROM sales_records GROUP BY department_id) s ON s.department_id = d.id "
        "ORDER BY execution_pct DESC"
    ), ordered=True, tags="dept,budget,pct"),

    # F08 headcount --------------------------------------------------------
    _q("F08-1", "F08", "公司一共有多少名员工", "SELECT COUNT(*) AS employee_count FROM employees", tags="count,employee"),
    _q("F08-2", "F08", "统计每个部门的员工人数", (
        "SELECT d.name AS department, COUNT(e.id) AS headcount FROM departments d "
        "LEFT JOIN employees e ON e.department_id = d.id GROUP BY d.id, d.name ORDER BY headcount DESC"
    ), ordered=True, tags="dept,count"),
    _q("F08-3", "F08", "统计每个区域的员工人数", (
        "SELECT d.region, COUNT(e.id) AS headcount FROM departments d "
        "LEFT JOIN employees e ON e.department_id = d.id GROUP BY d.region ORDER BY headcount DESC"
    ), ordered=True, tags="region,count"),
    _q("F08-4", "F08", "2023 年入职的员工有多少名", (
        "SELECT COUNT(*) AS headcount FROM employees WHERE hire_date LIKE '2023%'"
    ), tags="count,filter"),
    _q("F08-5", "F08", "按入职年份统计员工人数，按年份升序排列", (
        "SELECT substr(hire_date, 1, 4) AS hire_year, COUNT(*) AS headcount FROM employees "
        "GROUP BY hire_year ORDER BY hire_year"
    ), ordered=True, tags="count,year"),
    _q("F08-6", "F08", "统计每个部门的员工人数，按人数从多到少排列", (
        "SELECT d.name AS department, COUNT(e.id) AS headcount FROM departments d "
        "LEFT JOIN employees e ON e.department_id = d.id GROUP BY d.id, d.name ORDER BY headcount DESC"
    ), ordered=True, tags="dept,count"),

    # F09 salary -----------------------------------------------------------
    _q("F09-1", "F09", "全体员工的平均基本工资是多少", (
        "SELECT ROUND(AVG(base_salary), 2) AS avg_base_salary FROM employees"
    ), tags="salary,avg"),
    _q("F09-2", "F09", "统计每个部门的平均基本工资", (
        "SELECT d.name AS department, ROUND(AVG(e.base_salary), 2) AS avg_base_salary "
        "FROM departments d JOIN employees e ON e.department_id = d.id GROUP BY d.id, d.name"
    ), tags="dept,salary,avg"),
    _q("F09-3", "F09", "各岗位所属部门的平均基本工资，按工资从高到低排序", (
        "SELECT d.name AS department, ROUND(AVG(e.base_salary), 2) AS avg_base_salary "
        "FROM departments d JOIN employees e ON e.department_id = d.id GROUP BY d.id, d.name ORDER BY avg_base_salary DESC"
    ), ordered=True, tags="dept,salary,avg"),
    _q("F09-4", "F09", "找出平均基本工资超过 25000 的部门", (
        "SELECT d.name AS department, ROUND(AVG(e.base_salary), 2) AS avg_base_salary "
        "FROM departments d JOIN employees e ON e.department_id = d.id GROUP BY d.id, d.name HAVING AVG(e.base_salary) > 25000"
    ), tags="dept,salary,having"),
    _q("F09-5", "F09", "基本工资最高的员工是谁", (
        "SELECT name AS employee, base_salary FROM employees ORDER BY base_salary DESC LIMIT 1"
    ), ordered=True, tags="salary,max"),
    _q("F09-6", "F09", "基本工资最低的员工是谁", (
        "SELECT name AS employee, base_salary FROM employees ORDER BY base_salary ASC LIMIT 1"
    ), ordered=True, tags="salary,min"),

    # F10 region -----------------------------------------------------------
    _q("F10-1", "F10", "统计每个区域的销售总额，按金额降序排列", (
        "SELECT d.region, SUM(s.amount) AS total_sales FROM departments d "
        "JOIN sales_records s ON s.department_id = d.id GROUP BY d.region ORDER BY total_sales DESC"
    ), ordered=True, tags="region,total"),
    _q("F10-2", "F10", "统计每个区域的员工人数和销售总额", (
        "SELECT d.region, SUM(c.headcount) AS headcount, COALESCE(SUM(s.total_sales), 0) AS total_sales "
        "FROM departments d "
        "JOIN (SELECT department_id, COUNT(*) AS headcount FROM employees GROUP BY department_id) c ON c.department_id = d.id "
        "LEFT JOIN (SELECT department_id, SUM(amount) AS total_sales FROM sales_records GROUP BY department_id) s ON s.department_id = d.id "
        "GROUP BY d.region ORDER BY total_sales DESC"
    ), ordered=True, tags="region,multi"),
    _q("F10-3", "F10", "统计每个区域的预算总额，按预算降序排列", (
        "SELECT region, SUM(budget) AS total_budget FROM departments GROUP BY region ORDER BY total_budget DESC"
    ), ordered=True, tags="region,budget"),
    _q("F10-4", "F10", "哪个区域的销售总额最高", (
        "SELECT d.region, SUM(s.amount) AS total_sales FROM departments d "
        "JOIN sales_records s ON s.department_id = d.id GROUP BY d.region ORDER BY total_sales DESC LIMIT 1"
    ), ordered=True, tags="region,max"),
    _q("F10-5", "F10", "区域销售总额占公司总销售额的比例（百分比），按比例降序排列", (
        "SELECT d.region, ROUND(SUM(s.amount) * 100.0 / (SELECT SUM(amount) FROM sales_records), 2) AS pct "
        "FROM departments d JOIN sales_records s ON s.department_id = d.id GROUP BY d.region ORDER BY pct DESC"
    ), ordered=True, tags="region,share"),

    # F11 quarter ranking --------------------------------------------------
    _q("F11-1", "F11", "订单数最多的前两个季度", (
        "SELECT quarter, SUM(orders_count) AS total_orders FROM sales_records "
        "GROUP BY quarter ORDER BY total_orders DESC LIMIT 2"
    ), ordered=True, tags="quarter,topn,orders"),
    _q("F11-2", "F11", "哪个季度的订单数最多", (
        "SELECT quarter, SUM(orders_count) AS total_orders FROM sales_records "
        "GROUP BY quarter ORDER BY total_orders DESC LIMIT 1"
    ), ordered=True, tags="quarter,max,orders"),
    _q("F11-3", "F11", "销售额最高的前三个季度", (
        "SELECT quarter, SUM(amount) AS total_sales FROM sales_records "
        "GROUP BY quarter ORDER BY total_sales DESC LIMIT 3"
    ), ordered=True, tags="quarter,topn"),
    _q("F11-4", "F11", "订单数最少的季度", (
        "SELECT quarter, SUM(orders_count) AS total_orders FROM sales_records "
        "GROUP BY quarter ORDER BY total_orders ASC LIMIT 1"
    ), ordered=True, tags="quarter,min,orders"),

    # F12 product ranking --------------------------------------------------
    _q("F12-1", "F12", "订单数最多的前两个产品线", (
        "SELECT product_line, SUM(orders_count) AS total_orders FROM sales_records "
        "GROUP BY product_line ORDER BY total_orders DESC LIMIT 2"
    ), ordered=True, tags="product,topn,orders"),
    _q("F12-2", "F12", "哪个产品线的订单数最多", (
        "SELECT product_line, SUM(orders_count) AS total_orders FROM sales_records "
        "GROUP BY product_line ORDER BY total_orders DESC LIMIT 1"
    ), ordered=True, tags="product,max,orders"),
    _q("F12-3", "F12", "平均单笔订单金额最高的前三个产品线", (
        "SELECT product_line, ROUND(SUM(amount) * 1.0 / SUM(orders_count), 2) AS avg_order_value "
        "FROM sales_records GROUP BY product_line ORDER BY avg_order_value DESC LIMIT 3"
    ), ordered=True, tags="product,topn,ratio"),
    _q("F12-4", "F12", "订单数最少的产品线及其订单数", (
        "SELECT product_line, SUM(orders_count) AS total_orders FROM sales_records "
        "GROUP BY product_line ORDER BY total_orders ASC LIMIT 1"
    ), ordered=True, tags="product,min,orders"),

    # F13 counts / distinct ------------------------------------------------
    _q("F13-1", "F13", "公司有多少个部门", "SELECT COUNT(*) AS dept_count FROM departments", tags="count,dept"),
    _q("F13-2", "F13", "销售记录一共覆盖多少个产品线", (
        "SELECT COUNT(DISTINCT product_line) AS product_line_count FROM sales_records"
    ), tags="count,distinct,product"),
    _q("F13-3", "F13", "销售记录一共覆盖多少个季度", (
        "SELECT COUNT(DISTINCT quarter) AS quarter_count FROM sales_records"
    ), tags="count,distinct,quarter"),
    _q("F13-4", "F13", "有多少名员工产生过销售记录", (
        "SELECT COUNT(DISTINCT employee_id) AS employee_count FROM sales_records"
    ), tags="count,distinct,employee"),
    _q("F13-5", "F13", "有多少个部门产生过销售记录", (
        "SELECT COUNT(DISTINCT department_id) AS dept_count FROM sales_records"
    ), tags="count,distinct,dept"),
    _q("F13-6", "F13", "销售记录一共有多少条", "SELECT COUNT(*) AS record_count FROM sales_records", tags="count"),
    _q("F13-7", "F13", "公司一共有多少个不同的职位", (
        "SELECT COUNT(DISTINCT title) AS title_count FROM employees"
    ), tags="count,distinct,title"),
    _q("F13-8", "F13", "一共有多少条订单数大于 20 的销售记录", (
        "SELECT COUNT(*) AS record_count FROM sales_records WHERE orders_count > 20"
    ), tags="count,filter"),

    # F14 no-sales / empty -------------------------------------------------
    _q("F14-1", "F14", "找出没有任何销售记录的部门", (
        "SELECT d.name AS department FROM departments d LEFT JOIN sales_records s "
        "ON s.department_id = d.id WHERE s.id IS NULL"
    ), tags="dept,outer,empty"),
    _q("F14-2", "F14", "找出没有销售记录的员工", (
        "SELECT e.name AS employee FROM employees e LEFT JOIN sales_records s "
        "ON s.employee_id = e.id WHERE s.id IS NULL"
    ), tags="employee,outer,empty"),
    _q("F14-3", "F14", "找出没有任何员工的部门", (
        "SELECT d.name AS department FROM departments d LEFT JOIN employees e "
        "ON e.department_id = d.id WHERE e.id IS NULL"
    ), tags="dept,outer,empty"),

    # F15 shares -----------------------------------------------------------
    _q("F15-1", "F15", "每个部门的销售总额占公司总销售额的比例（百分比）", (
        "SELECT d.name AS department, ROUND(SUM(s.amount) * 100.0 / (SELECT SUM(amount) FROM sales_records), 2) AS pct "
        "FROM departments d JOIN sales_records s ON s.department_id = d.id GROUP BY d.id, d.name ORDER BY pct DESC"
    ), ordered=True, tags="dept,share"),
    _q("F15-2", "F15", "销售部的销售额占公司总销售额的百分比", (
        "SELECT ROUND((SELECT SUM(amount) FROM sales_records WHERE department_id = 2) * 100.0 / "
        "(SELECT SUM(amount) FROM sales_records), 2) AS pct"
    ), tags="dept,share,single"),
    _q("F15-3", "F15", "各季度销售额占全年总销售额的比例（百分比）", (
        "SELECT quarter, ROUND(SUM(amount) * 100.0 / (SELECT SUM(amount) FROM sales_records), 2) AS pct "
        "FROM sales_records GROUP BY quarter ORDER BY pct DESC"
    ), ordered=True, tags="quarter,share"),
    _q("F15-4", "F15", "销售额最高的产品线占总销售额的百分比", (
        "SELECT product_line, ROUND(SUM(amount) * 100.0 / (SELECT SUM(amount) FROM sales_records), 2) AS pct "
        "FROM sales_records GROUP BY product_line ORDER BY pct DESC LIMIT 1"
    ), ordered=True, tags="product,share"),
    _q("F15-5", "F15", "研发部的销售额占公司总销售额的百分比", (
        "SELECT ROUND((SELECT SUM(amount) FROM sales_records WHERE department_id = 1) * 100.0 / "
        "(SELECT SUM(amount) FROM sales_records), 2) AS pct"
    ), tags="dept,share,single"),
    _q("F15-6", "F15", "各区域销售额占总销售额的比例（百分比），按比例降序排列", (
        "SELECT d.region, ROUND(SUM(s.amount) * 100.0 / (SELECT SUM(amount) FROM sales_records), 2) AS pct "
        "FROM departments d JOIN sales_records s ON s.department_id = d.id GROUP BY d.region ORDER BY pct DESC"
    ), ordered=True, tags="region,share"),

    # F16 filters ----------------------------------------------------------
    _q("F16-1", "F16", "2025 年第三季度企业版产品的销售总额是多少", (
        "SELECT SUM(amount) AS total_sales FROM sales_records "
        "WHERE quarter = '2025-Q3' AND product_line = '企业版'"
    ), tags="filter,single"),
    _q("F16-2", "F16", "销售部 2025 年第二季度的销售总额", (
        "SELECT SUM(amount) AS total_sales FROM sales_records "
        "WHERE department_id = 2 AND quarter = '2025-Q2'"
    ), tags="filter,single"),
    _q("F16-3", "F16", "华东地区 2025 年的销售总额", (
        "SELECT SUM(s.amount) AS total_sales FROM sales_records s "
        "JOIN departments d ON d.id = s.department_id WHERE d.region = '华东'"
    ), tags="filter,single,join"),
    _q("F16-4", "F16", "2023 年入职的员工姓名", (
        "SELECT name AS employee FROM employees WHERE hire_date LIKE '2023%' ORDER BY id"
    ), ordered=True, tags="filter,employee"),
    _q("F16-5", "F16", "职位名称中包含“工程师”的员工姓名、部门和技术职称", (
        "SELECT e.name AS employee, d.name AS department, e.title FROM employees e "
        "JOIN departments d ON d.id = e.department_id WHERE e.title LIKE '%工程师%' ORDER BY e.id"
    ), ordered=True, tags="filter,join"),
    _q("F16-6", "F16", "华北地区的销售总额", (
        "SELECT SUM(s.amount) AS total_sales FROM sales_records s "
        "JOIN departments d ON d.id = s.department_id WHERE d.region = '华北'"
    ), tags="filter,single,join"),
    _q("F16-7", "F16", "定制开发产品线的销售总额", (
        "SELECT SUM(amount) AS total_sales FROM sales_records WHERE product_line = '定制开发'"
    ), tags="filter,single"),
    _q("F16-8", "F16", "公司 2025 年的销售总额", (
        "SELECT SUM(amount) AS total_sales FROM sales_records WHERE quarter LIKE '2025%'"
    ), tags="filter,single"),

    # F17 having -----------------------------------------------------------
    _q("F17-1", "F17", "销售总额不低于 70 万的部门及其销售额", _DEPT_SALES + " HAVING COALESCE(SUM(s.amount), 0) >= 700000 ORDER BY total_sales DESC", ordered=True, tags="dept,having"),
    _q("F17-2", "F17", "订单总数不少于 20 的员工", (
        "SELECT e.name AS employee, SUM(s.orders_count) AS total_orders FROM employees e "
        "JOIN sales_records s ON s.employee_id = e.id GROUP BY e.id, e.name HAVING SUM(s.orders_count) >= 20 ORDER BY total_orders DESC"
    ), ordered=True, tags="employee,having"),
    _q("F17-3", "F17", "销售总额超过 80 万的产品线", (
        "SELECT product_line, SUM(amount) AS total_sales FROM sales_records "
        "GROUP BY product_line HAVING SUM(amount) > 800000 ORDER BY total_sales DESC"
    ), ordered=True, tags="product,having"),
    _q("F17-4", "F17", "员工人数不少于 2 人的部门", (
        "SELECT d.name AS department, COUNT(e.id) AS headcount FROM departments d "
        "JOIN employees e ON e.department_id = d.id GROUP BY d.id, d.name HAVING COUNT(e.id) >= 2 ORDER BY headcount DESC"
    ), ordered=True, tags="dept,having"),
    _q("F17-5", "F17", "销售总额超过 100 万的季度", (
        "SELECT quarter, SUM(amount) AS total_sales FROM sales_records "
        "GROUP BY quarter HAVING SUM(amount) > 1000000 ORDER BY total_sales DESC"
    ), ordered=True, tags="quarter,having"),

    # F18 max / min --------------------------------------------------------
    _q("F18-1", "F18", "销售额最高的季度", (
        "SELECT quarter, SUM(amount) AS total_sales FROM sales_records "
        "GROUP BY quarter ORDER BY total_sales DESC LIMIT 1"
    ), ordered=True, tags="quarter,max"),
    _q("F18-2", "F18", "预算最高的部门", (
        "SELECT name AS department, budget FROM departments ORDER BY budget DESC LIMIT 1"
    ), ordered=True, tags="dept,max"),
    _q("F18-3", "F18", "入职时间最晚的员工", (
        "SELECT name AS employee, hire_date FROM employees ORDER BY hire_date DESC LIMIT 1"
    ), ordered=True, tags="employee,max,date"),
    _q("F18-4", "F18", "入职时间最早的员工", (
        "SELECT name AS employee, hire_date FROM employees ORDER BY hire_date ASC LIMIT 1"
    ), ordered=True, tags="employee,min,date"),
    _q("F18-5", "F18", "基本工资最高的员工及其所在部门", (
        "SELECT e.name AS employee, d.name AS department, e.base_salary FROM employees e "
        "JOIN departments d ON d.id = e.department_id ORDER BY e.base_salary DESC LIMIT 1"
    ), ordered=True, tags="employee,max,join"),
    _q("F18-6", "F18", "订单数最多的员工", (
        "SELECT e.name AS employee, SUM(s.orders_count) AS total_orders FROM employees e "
        "JOIN sales_records s ON s.employee_id = e.id GROUP BY e.id, e.name ORDER BY total_orders DESC LIMIT 1"
    ), ordered=True, tags="employee,max,orders"),

    # F19 multi-metric -----------------------------------------------------
    _q("F19-1", "F19", "每个部门的员工人数和销售总额", _DEPT_STATS + " ORDER BY total_sales DESC", ordered=True, tags="dept,multi"),
    _q("F19-2", "F19", "每个部门的销售总额和人均销售额", _DEPT_STATS.replace(
        "c.headcount, COALESCE(s.total_sales, 0) AS total_sales",
        "COALESCE(s.total_sales, 0) AS total_sales, ROUND(COALESCE(s.total_sales, 0) * 1.0 / c.headcount, 2) AS per_capita_sales",
    ) + " ORDER BY per_capita_sales DESC", ordered=True, tags="dept,multi,percapita"),
    _q("F19-3", "F19", "每个部门的销售总额和订单总数", (
        "SELECT d.name AS department, COALESCE(SUM(s.amount), 0) AS total_sales, "
        "COALESCE(SUM(s.orders_count), 0) AS total_orders FROM departments d "
        "LEFT JOIN sales_records s ON s.department_id = d.id GROUP BY d.id, d.name ORDER BY total_sales DESC"
    ), ordered=True, tags="dept,multi,orders"),
    _q("F19-4", "F19", "每个产品线的销售总额和订单总数", (
        "SELECT product_line, SUM(amount) AS total_sales, SUM(orders_count) AS total_orders "
        "FROM sales_records GROUP BY product_line ORDER BY total_sales DESC"
    ), ordered=True, tags="product,multi,orders"),
    _q("F19-5", "F19", "每个季度的销售总额和订单总数", (
        "SELECT quarter, SUM(amount) AS total_sales, SUM(orders_count) AS total_orders "
        "FROM sales_records GROUP BY quarter ORDER BY quarter"
    ), ordered=True, tags="quarter,multi,orders"),

    # F20 NULL handling ----------------------------------------------------
    _q("F20-1", "F20", "查询部门名称和区域，区域为空时显示“未知”", (
        "SELECT name AS department, COALESCE(region, '未知') AS region FROM departments ORDER BY id"
    ), ordered=True, tags="dept,null"),
    _q("F20-2", "F20", "列出所有员工及其销售总额，没有销售的记为 0", _EMPLOYEE_SALES + " ORDER BY employee", ordered=True, tags="employee,outer,null"),
    _q("F20-3", "F20", "列出所有部门及其销售总额，没有销售的记为 0", _DEPT_SALES + " ORDER BY d.id", ordered=True, tags="dept,outer,null"),

    # F21 window / cumulative ---------------------------------------------
    _q("F21-1", "F21", "按季度计算累计销售额", (
        "SELECT quarter, SUM(amount) AS quarter_sales, "
        "SUM(SUM(amount)) OVER (ORDER BY quarter) AS cumulative_sales "
        "FROM sales_records GROUP BY quarter ORDER BY quarter"
    ), ordered=True, tags="quarter,window"),
    _q("F21-2", "F21", "按销售额给部门排名", (
        "SELECT d.name AS department, SUM(s.amount) AS total_sales, "
        "RANK() OVER (ORDER BY SUM(s.amount) DESC) AS sales_rank "
        "FROM departments d JOIN sales_records s ON s.department_id = d.id "
        "GROUP BY d.id, d.name ORDER BY total_sales DESC"
    ), ordered=True, tags="dept,window"),
    _q("F21-3", "F21", "按季度计算累计订单数", (
        "SELECT quarter, SUM(orders_count) AS quarter_orders, "
        "SUM(SUM(orders_count)) OVER (ORDER BY quarter) AS cumulative_orders "
        "FROM sales_records GROUP BY quarter ORDER BY quarter"
    ), ordered=True, tags="quarter,window,orders"),

    # F22 comparisons ------------------------------------------------------
    _q("F22-1", "F22", "销售额高于全公司员工平均销售额的员工", (
        "SELECT e.name AS employee, SUM(s.amount) AS total_sales FROM employees e "
        "JOIN sales_records s ON s.employee_id = e.id GROUP BY e.id, e.name "
        "HAVING SUM(s.amount) > (SELECT AVG(t) FROM (SELECT SUM(amount) AS t FROM sales_records GROUP BY employee_id)) "
        "ORDER BY total_sales DESC"
    ), ordered=True, tags="employee,compare"),
    _q("F22-2", "F22", "销售总额高于部门平均销售总额的部门", (
        "SELECT department, total_sales FROM (SELECT d.name AS department, COALESCE(SUM(s.amount), 0) AS total_sales "
        "FROM departments d LEFT JOIN sales_records s ON s.department_id = d.id GROUP BY d.id, d.name) "
        "WHERE total_sales > (SELECT AVG(t) FROM (SELECT COALESCE(SUM(s2.amount), 0) AS t FROM departments d2 "
        "LEFT JOIN sales_records s2 ON s2.department_id = d2.id GROUP BY d2.id)) ORDER BY total_sales DESC"
    ), ordered=True, tags="dept,compare"),
    _q("F22-3", "F22", "销售总额高于产品线平均销售额的产品线", (
        "SELECT product_line, SUM(amount) AS total_sales FROM sales_records GROUP BY product_line "
        "HAVING SUM(amount) > (SELECT AVG(t) FROM (SELECT SUM(amount) AS t FROM sales_records GROUP BY product_line)) "
        "ORDER BY total_sales DESC"
    ), ordered=True, tags="product,compare"),
    _q("F22-4", "F22", "销售总额高于季度平均销售额的季度", (
        "SELECT quarter, SUM(amount) AS total_sales FROM sales_records GROUP BY quarter "
        "HAVING SUM(amount) > (SELECT AVG(t) FROM (SELECT SUM(amount) AS t FROM sales_records GROUP BY quarter)) "
        "ORDER BY total_sales DESC"
    ), ordered=True, tags="quarter,compare"),
    _q("F22-5", "F22", "销售额高于本部门平均销售额的员工", (
        "SELECT e.name AS employee, d.name AS department, SUM(s.amount) AS total_sales "
        "FROM employees e JOIN departments d ON d.id = e.department_id "
        "JOIN sales_records s ON s.employee_id = e.id "
        "GROUP BY e.id, e.name, d.name, e.department_id "
        "HAVING SUM(s.amount) > (SELECT AVG(t) FROM (SELECT SUM(s2.amount) AS t FROM sales_records s2 "
        "JOIN employees e2 ON e2.id = s2.employee_id WHERE e2.department_id = e.department_id GROUP BY s2.employee_id)) "
        "ORDER BY total_sales DESC"
    ), ordered=True, tags="employee,compare"),
]


__all__ = ["QUESTIONS", "DEV_FIXTURE_TABLES"]


# ---------------------------------------------------------------------------
# Gold calibration after the first labeling pass.
#
# Judge rules require identical column counts. Models naturally return
# "entity + metric" for list/which/top-N questions, so those keep two columns and
# the question text explicitly asks for them ("返回X和Y"). Only questions that ask
# for a single fact ("是多少") return one column.
# ---------------------------------------------------------------------------

_CALIBRATED_GOLD = {
    "F05-2": "SELECT per_capita_sales FROM (" + _DEPT_PER_CAPITA + ") WHERE department = '销售部'",
    "F05-5": "SELECT per_capita_sales FROM (" + _DEPT_PER_CAPITA + ") WHERE department = '研发部'",
    "F06-2": "SELECT per_capita_orders FROM (" + _DEPT_PER_CAPITA_ORDERS + ") WHERE department = '销售部'",
    "F21-2": "SELECT d.name AS department, RANK() OVER (ORDER BY SUM(s.amount) DESC) AS sales_rank "
             "FROM departments d JOIN sales_records s ON s.department_id = d.id "
             "GROUP BY d.id, d.name ORDER BY sales_rank",
}

_RETURN_HINT = {
    "F01-5": "返回部门名称和销售总额",
    "F02-3": "返回季度和销售总额",
    "F03-2": "返回产品线和销售总额",
    "F03-5": "返回产品线和订单数",
    "F04-2": "返回员工姓名和销售总额",
    "F05-3": "返回部门名称和人均销售额",
    "F05-6": "返回部门名称和人均销售额",
    "F06-3": "返回部门名称和人均订单数",
    "F06-5": "返回部门名称和人均订单数",
    "F09-4": "返回部门名称和平均基本工资",
    "F09-5": "返回员工姓名和基本工资",
    "F09-6": "返回员工姓名和基本工资",
    "F10-4": "返回区域和销售总额",
    "F11-1": "返回季度和订单总数",
    "F11-2": "返回季度和订单总数",
    "F11-3": "返回季度和销售总额",
    "F11-4": "返回季度和订单总数",
    "F12-1": "返回产品线和订单总数",
    "F12-2": "返回产品线和订单总数",
    "F12-3": "返回产品线和平均单笔金额",
    "F15-2": "返回百分比",
    "F15-4": "返回产品线和百分比",
    "F15-5": "返回百分比",
    "F17-2": "返回员工姓名和订单总数",
    "F17-3": "返回产品线和销售总额",
    "F17-4": "返回部门名称和员工人数",
    "F17-5": "返回季度和销售总额",
    "F18-1": "返回季度和销售总额",
    "F18-3": "返回员工姓名和入职时间",
    "F18-4": "返回员工姓名和入职时间",
    "F18-5": "返回员工姓名、部门和基本工资",
    "F18-6": "返回员工姓名和订单总数",
    "F21-1": "返回季度、季度销售额和累计销售额",
    "F21-2": "返回部门名称和排名",
    "F21-3": "返回季度、季度订单数和累计订单数",
    "F22-1": "返回员工姓名和销售总额",
    "F22-2": "返回部门名称和销售总额",
    "F22-3": "返回产品线和销售总额",
    "F22-4": "返回季度和销售总额",
    "F22-5": "返回员工姓名和销售总额",
}

for _question in QUESTIONS:
    if _question["id"] in _CALIBRATED_GOLD:
        _question["gold_sql"] = " ".join(_CALIBRATED_GOLD[_question["id"]].split())
    if _question["id"] in _RETURN_HINT:
        _base = _question["question"].split("，返回")[0]
        _question["question"] = _base + "，" + _RETURN_HINT[_question["id"]]
