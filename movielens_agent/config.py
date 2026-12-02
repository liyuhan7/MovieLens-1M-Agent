"""Unified paths, time-split boundaries, domain vocabularies, and local Hadoop/JDK discovery."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE_DIR = Path(__file__).resolve().parent
STATIC_DIR = PACKAGE_DIR / "static"

DEFAULT_WORKSPACE = ROOT / "outputs" / "workspace"
DEFAULT_JAVA_HOME = Path(r"D:\ml1m-java")
DEFAULT_HADOOP_RUNTIME = Path(r"D:\ml1m-hadoop-runtime")

# Fixed dataset temporal split boundaries (UTC)
T1 = 1009843200  # 2002-01-01T00:00:00Z (training cutoff)
T2 = 1025481600  # 2002-07-01T00:00:00Z (validation cutoff; >T2 is test)

TABLES = ("ratings", "users", "movies")

GENRES = (
    "Action", "Adventure", "Animation", "Children's", "Comedy", "Crime",
    "Documentary", "Drama", "Fantasy", "Film-Noir", "Horror", "Musical",
    "Mystery", "Romance", "Sci-Fi", "Thriller", "War", "Western",
)

GENRE_ZH = {
    "Action": "动作", "Adventure": "冒险", "Animation": "动画", "Children's": "儿童",
    "Comedy": "喜剧", "Crime": "犯罪", "Documentary": "纪录", "Drama": "剧情",
    "Fantasy": "奇幻", "Film-Noir": "黑色电影", "Horror": "恐怖", "Musical": "音乐剧",
    "Mystery": "悬疑", "Romance": "爱情", "Sci-Fi": "科幻", "Thriller": "惊悚",
    "War": "战争", "Western": "西部",
}

AGE_LABELS = {
    1: "18 岁以下", 18: "18-24 岁", 25: "25-34 岁", 35: "35-44 岁",
    45: "45-49 岁", 50: "50-55 岁", 56: "56 岁及以上",
}

OCCUPATION_LABELS = {
    0: "其他或未说明", 1: "学术 / 教育", 2: "艺术", 3: "文职 / 行政",
    4: "高校学生", 5: "客服支持", 6: "医疗健康", 7: "管理层",
    8: "农林渔业", 9: "家务", 10: "中小学生", 11: "法律",
    12: "程序员", 13: "退休", 14: "销售 / 市场", 15: "科研人员",
    16: "自由职业", 17: "技术 / 工程", 18: "技工", 19: "待业", 20: "写作",
}

RULE_LABELS = {
    "U0": "正常保留", "U1a": "截断多余字段", "U1b": "字段数异常隔离", "U1c": "单冒号分隔修复",
    "U2": "非法性别置空登记", "U3": "非法年龄段置空登记", "U4": "非法职业置空登记",
    "U5a": "邮编空白规整", "U5b": "邮编格式修复", "U5c": "异常邮编登记", "U6": "重复用户去重",
    "M0": "正常保留", "M1": "电影分隔符修复", "M2": "缺失标题或结构异常隔离", "M3": "异常年份登记",
    "M4": "电影类型规整修复", "M5a": "重复 MovieID 去重", "M5b": "同名同年份电影归并去重", "M8": "字符乱码修复",
    "R0": "正常保留", "R1a": "截断多余字段", "R1b": "逗号分隔符修复", "R1c": "字段异常隔离",
    "R2": "非数值评分隔离", "R3": "评分越界隔离", "R4": "非法时间戳隔离", "R5": "毫秒时间戳转秒",
    "R6": "时间超出有效范围隔离", "R7": "重复用户电影评分去重（留最新）",
    "R8a": "偏移用户 ID 修复", "R8b": "偏移电影 ID 修复", "R9": "悬空外键引用隔离",
}

TASK_NAMES = {
    "cleaning": "数据清洗与质量评估",
    "classification": "高分评分预测",
    "clustering": "用户偏好分群",
    "reduction": "用户画像降维与聚类对照",
    "recommend": "电影个性化推荐",
    "community": "电影社区发现",
    "link": "电影链接分析",
}

ALG_NAMES = {
    "hadoop_clean": "Hadoop MapReduce 清洗与五维评分",
    "logistic_regression": "逻辑回归",
    "decision_tree": "决策树",
    "kmeans": "K-Means",
    "dbscan": "DBSCAN",
    "pca": "PCA",
    "truncated_svd": "Truncated SVD",
    "content": "基于内容推荐",
    "item_item": "Item-Item 协同过滤",
    "agglomerative": "凝聚式层次聚类",
    "pagerank": "PageRank",
    "random_walk": "随机游走",
}

TASK_ALGORITHMS = {
    "cleaning": ("hadoop_clean",),
    "classification": ("logistic_regression", "decision_tree"),
    "clustering": ("kmeans", "dbscan"),
    "reduction": ("pca", "truncated_svd"),
    "recommend": ("content", "item_item"),
    "community": ("kmeans", "agglomerative"),
    "link": ("pagerank", "random_walk"),
}


def workspace_dir() -> Path:
    custom = os.environ.get("ML_WORKSPACE_DIR")
    return Path(custom).resolve() if custom else DEFAULT_WORKSPACE


def cleaning_dir() -> Path:
    return workspace_dir() / "cleaning"


def analytics_dir() -> Path:
    return workspace_dir() / "analytics"


def graph_dir() -> Path:
    return workspace_dir() / "graph"


def runs_dir() -> Path:
    return workspace_dir() / "runs"


def _existing_java_dir(candidates: list[Path | str]) -> Path | None:
    for candidate in candidates:
        path = Path(candidate)
        if (path / "bin" / "javac.exe").is_file() or (path / "bin" / "java.exe").is_file():
            return path
    return None


def java_home() -> Path:
    """Locate the JDK 17 installation used for compilation and local Hadoop jobs."""
    env = os.environ.get("ML_JAVA_HOME")
    program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    local_appdata = os.environ.get("LOCALAPPDATA", "")
    candidates: list[Path | str] = []
    if env:
        candidates.append(env)
    candidates.append(DEFAULT_JAVA_HOME)
    candidates += sorted(Path(program_files).glob("Eclipse Adoptium/jdk-17*"), reverse=True)
    candidates += sorted(Path(program_files).glob("Java/jdk-17*"), reverse=True)
    candidates += sorted(Path(program_files).glob("Microsoft/jdk-17*"), reverse=True)
    if local_appdata:
        candidates += sorted(Path(local_appdata).glob("Programs/Eclipse Adoptium/jdk-17*"), reverse=True)
    found = _existing_java_dir(candidates)
    if found:
        return found
    javac = shutil.which("javac")
    if javac:
        return Path(javac).resolve().parents[1]
    raise RuntimeError("未找到 JDK 17：请安装 JDK 17 并把 ML_JAVA_HOME 指向其安装目录")


def java_exe() -> Path:
    exe = java_home() / "bin" / "java.exe"
    if not exe.is_file():
        raise RuntimeError(f"JDK 17 缺少 java.exe：{exe}")
    return exe


def hadoop_runtime() -> Path:
    """Locate the Hadoop 3.3.6 client-jar runtime prepared by setup_hadoop.ps1."""
    env = os.environ.get("ML_HADOOP_RUNTIME")
    candidates: list[Path | str] = ([env] if env else []) + [DEFAULT_HADOOP_RUNTIME]
    for candidate in candidates:
        path = Path(candidate)
        if list((path / "jars").glob("hadoop-client-api-*.jar")):
            return path
    raise RuntimeError(
        "未找到 Hadoop 本地运行依赖：请先运行 .\\setup_hadoop.ps1，或将 ML_HADOOP_RUNTIME 指向包含 jars/ 与 bin/ 的目录"
    )
