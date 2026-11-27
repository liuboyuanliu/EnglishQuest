"""Portable test fixtures so the full unittest suite passes on fresh GitHub clones without ecdict.db."""

from __future__ import annotations

import csv
import sys
from pathlib import Path

from core import build_dictionary
from locations import resolve_root, temp_root

_MINI_ECDICT_ROWS = [
    ["go", "gəʊ", "v", "v. 去；离开；进行", "p:went/d:gone/i:going/3:goes", "zk gk cet4"],
    ["went", "went", "v", "v. 去（go的过去式）", "0:go/1:p", ""],
    ["going", "'ɡəʊɪŋ", "v", "v. 去（go的现在分词）", "0:go/1:i", ""],
    ["experience", "ɪk'spɪərɪəns", "n/v", "n. 经验；经历\\nv. 经历；体验", "p:experienced/d:experienced/i:experiencing/s:experiences", "zk gk cet4"],
    ["experienced", "ɪk'spɪərɪənst", "a/v", "a. 有经验的\\nv. 经历", "0:experience/1:pd", "cet4"],
    ["be", "bi:", "v", "v. 是；存在", "p:was/d:been/i:being/3:is", "zk gk"],
    ["was", "wɒz", "v", "v. 是（be的过去式）", "0:be/1:p", ""],
    ["were", "wɜ:", "v", "v. 是（be的过去式复数）", "0:be/1:p", ""],
    ["child", "tʃaɪld", "n", "n. 儿童；小孩", "s:children", "zk gk"],
    ["children", "'tʃɪldrən", "n", "n. 儿童（child的复数）", "0:child/1:s", ""],
    ["good", "ɡʊd", "a", "a. 好的；优良的", "r:better/t:best", "zk gk"],
    ["well", "wel", "ad", "ad. 很好地；充分地", "r:better/t:best", "zk gk"],
    ["better", "'betə", "a/ad", "a. 更好的\\nad. 更好地", "0:good/1:r", "zk gk"],
    ["run", "rʌn", "v", "v. 跑；运行", "p:ran/d:run/i:running/3:runs", "zk gk"],
    ["running", "'rʌnɪŋ", "v/n", "v. 跑；运行（run的现在分词）", "0:run/1:i", ""],
    ["study", "'stʌdi", "v/n", "v. 学习；研究\\nn. 学习", "p:studied/d:studied/i:studying/3:studies/s:studies", "zk gk"],
    ["studies", "'stʌdiz", "v/n", "v. 学习（study的第三人称单数）", "0:study/1:3s", ""],
    ["buy", "baɪ", "v", "v. 买；购买", "p:bought/d:bought/i:buying/3:buys", "zk gk"],
    ["bought", "bɔ:t", "v", "v. 买（buy的过去式）", "0:buy/1:pd", ""],
    ["give", "ɡɪv", "v", "v. 给；提供", "p:gave/d:given/i:giving/3:gives", "zk gk"],
    ["give up", "", "", "放弃；投降", "", "zk gk"],
    ["look", "lʊk", "v", "v. 看；看起来", "p:looked/d:looked/i:looking/3:looks", "zk gk"],
    ["look forward to", "", "", "期待；盼望", "", "zk gk cet4"],
    ["on", "ɒn", "prep", "prep. 在……之上", "", "zk gk"],
    ["left", "left", "n/a", "n. 左边\\na. 左边的", "", "zk gk"],
    ["on the left", "", "", "在左边", "", "zk gk"],
    ["be used to", "", "", "习惯于", "", "zk gk"],
    ["used", "ju:zd", "a/v", "a. 习惯的；旧的", "0:use/1:pd", "zk gk"],
    ["take", "teɪk", "v", "v. 拿；采取；花费", "p:took/d:taken/i:taking/3:takes", "zk gk"],
    ["take care of", "", "", "照顾；照料", "", "zk gk"],
    ["important", "ɪm'pɔ:tnt", "a", "a. 重要的；重大的", "", "zk gk cet4"],
    ["waiting", "'weɪtɪŋ", "n/a", "n. 等待\\na. 等待的", "0:wait/1:i", ""],
    ["room", "ru:m", "n", "n. 房间；空间", "s:rooms", "zk gk"],
    ["waiting room", "", "", "候诊室；候车室", "", ""],
    ["exchange", "ɪks'tʃeɪndʒ", "v/n", "v. 交换；交流\\nn. 交换", "p:exchanged/d:exchanged/i:exchanging", "gk cet4"],
    ["word", "wɜ:d", "n", "n. 单词；话语", "s:words", "zk gk"],
    ["words", "wɜ:dz", "n", "n. 话语；言语", "0:word/1:s", ""],
    ["wonder", "'wʌndə", "v/n", "v. 想知道；疑惑\\nn. 奇迹", "p:wondered/d:wondered/i:wondering", "zk gk cet4"],
    ["help", "help", "v/n", "v. 帮助；避免", "p:helped/d:helped/i:helping", "zk gk"],
    ["could", "kʊd", "v", "v. 能够（can的过去式）", "0:can/1:p", "zk gk"],
    ["think", "θɪŋk", "v", "v. 想；认为", "p:thought/d:thought/i:thinking", "zk gk"],
    ["thinking", "'θɪŋkɪŋ", "v/n", "v. 思考；想法", "0:think/1:i", ""],
    ["brand", "brænd", "n", "n. 品牌；商标", "", "gk cet4"],
    ["new", "nju:", "a", "a. 新的；崭新的", "", "zk gk"],
    ["brand new", "", "", "全新的", "", ""],
    ["textbook", "'tekstbʊk", "n", "n. 教科书；课本", "s:textbooks", "gk cet4"],
    ["traffic", "'træfɪk", "n", "n. 交通；通信量", "", "zk gk cet4"],
    ["break", "breɪk", "v/n", "v. 打破；中断", "p:broke/d:broken/i:breaking", "zk gk"],
    ["leg", "leɡ", "n", "n. 腿", "s:legs", "zk gk"],
    ["quiet", "'kwaɪət", "a", "a. 安静的", "", "zk gk"],
    ["always", "'ɔ:lweɪz", "ad", "ad. 总是；一直", "", "zk gk"],
    ["season", "'si:zn", "n", "n. 季节", "s:seasons", "zk gk"],
    ["seasons", "'si:znz", "n", "n. 季节（复数）", "0:season/1:s", ""],
    ["overcast", "'əʊvəkɑ:st", "a", "a. 阴天的；阴沉的", "", "cet6"],
    ["remain", "rɪ'meɪn", "v", "v. 保持；仍然是", "p:remained/d:remained/i:remaining", "gk cet4"],
    ["remained", "rɪ'meɪnd", "v", "v. 保持（remain的过去式）", "0:remain/1:pd", ""],
    ["hospice", "'hɒspɪs", "n", "n. 临终关怀医院；收容所", "", ""],
    ["discharged", "dɪs'tʃɑ:dʒd", "v", "v. 出院；释放", "0:discharge/1:pd", "cet4"],
    ["outpatient", "'aʊtpeɪʃnt", "n", "n. 门诊病人", "", ""],
    ["anyone", "'eniwʌn", "pron", "pron. 任何人", "", "zk gk"],
    ["need", "ni:d", "n/v", "n. 需要\\nv. 需要", "", "zk gk"],
]


def ensure_ecdict_db() -> Path:
    """Return a real ecdict.db if installed locally, else build a fast self-contained test fixture DB."""
    here = Path(__file__).resolve().parent
    candidates = [
        here / "ecdict.db",
        resolve_root() / "ecdict.db",
        Path(sys.executable).resolve().parent.parent / "ecdict.db",
    ]
    for cand in candidates:
        if cand.is_file() and cand.stat().st_size > 4096:
            return cand

    dest_dir = temp_root()
    fixture_db = dest_dir / "fixture_ecdict.db"
    if fixture_db.is_file() and fixture_db.stat().st_size > 4096:
        return fixture_db

    csv_path = dest_dir / "fixture_ecdict.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["word", "phonetic", "pos", "translation", "exchange", "tag"])
        w.writerows(_MINI_ECDICT_ROWS)
    build_dictionary(csv_path, fixture_db)
    return fixture_db


class _StubRawNmtWorker:
    """Deterministic raw-NMT stub used ONLY on fresh clones without optional Argos NMT installed.

    Returns intentionally literal NMT strings so real contextual disambiguation, idiom protection,
    cache isolation, and HTTP pipeline code in ``LocalContextualNMTProvider`` are thoroughly tested.
    """

    def is_available(self) -> bool:
        return True

    def translate(self, text: str, timeout: float = 15.0) -> str:
        low = (text or "").strip().lower()
        table = {
            "the waiting room was empty except for an old man.": "除了一个老人以外，等待室是空的。",
            "the waiting room was crowded with commuters.": "等待室里挤满了通勤者。",
            "the need to exchange words with anyone.": "需要和任何人交换词语。",
            "i couldn't help but wonder what she was thinking.": "我忍不住想知道她在想什么。",
            "break a leg tonight!": "今晚打断一条腿！",
            "my english textbook, from my first year midterms onwards, remained brand new.": "我的英语课本从高一期中考试以后就一直是全新的。",
            "the train left the platform before we arrived.": "火车在我们到达前就离开了站台。",
        }
        for k, v in table.items():
            if k in low:
                return v
        if "waiting room" in low:
            return f"等待室：{text}"
        return f"译文：{text}"

    def close(self) -> None:
        pass


def attach_stub_nmt_if_unavailable(translator) -> None:
    """If optional Argos NMT isn't installed locally, attach a raw-literal stub so disambiguation tests run."""
    nmt = getattr(translator, "_nmt", None)
    if nmt is not None and not nmt.is_available():
        nmt._worker = _StubRawNmtWorker()

