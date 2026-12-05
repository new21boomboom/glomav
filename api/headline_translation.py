"""Reuse headline translations and handle clearly in-language titles locally."""
import re
from functools import lru_cache

from opencc import OpenCC

HAN = re.compile(r'[\u3400-\u9fff]')
NON_CHINESE = re.compile(r'[\u3040-\u30ff\u31f0-\u31ff\u1100-\u11ff\u3130-\u318f\uac00-\ud7ff]')
CHINESE_CONTEXT = re.compile(r'以及|表示|将于|將於|同比|环比|環比|个股|個股|个百分点|個百分點|上漲|上涨|下跌|股市|開盤|开盘|收盤|收盘|央行|利率|通脹|通胀|美聯儲|美联储|國內|国内')
ENGLISH_CONTEXT = re.compile(r'\b(the|and|with|from|after|before|as|amid|over|into|said|says|rises?|falls?|stocks|shares|markets|prices|yields|economic|forecast|index|inflation|jobs)\b', re.I)


@lru_cache(maxsize=1)
def simplified():
    return OpenCC('t2s')


def local_title(title, lang):
    cleaned = ' '.join(title.split())
    if not cleaned or len(cleaned) > 240:
        return None
    if lang == 'en':
        letters_are_ascii = all(not char.isalpha() or char.isascii() for char in cleaned)
        words = re.findall(r'[A-Za-z]+', cleaned)
        if letters_are_ascii and len(words) >= 4 and len(ENGLISH_CONTEXT.findall(cleaned)) >= 2:
            return cleaned
    elif len(HAN.findall(cleaned)) >= 6 and not NON_CHINESE.search(cleaned) and CHINESE_CONTEXT.search(cleaned):
        # Leave headlines with long Latin-script passages to the translation model.
        if not re.search(r'\b(?:[A-Za-z]{3,}[ \t]+){3}[A-Za-z]{3,}\b', cleaned):
            return simplified().convert(cleaned)
    return None


def plan(db, rows, lang, separate_ids):
    field = 'title_en' if lang == 'en' else 'title_zh'
    originals = {row['title'] for row in rows if row['id'] not in separate_ids}
    saved = {}
    if originals:
        params = ','.join('?' for _ in originals)
        saved = {row['title']:row['translated'] for row in db.execute(
            f'SELECT title, MIN({field}) AS translated FROM events '
            f'WHERE title IN ({params}) AND {field} IS NOT NULL AND LENGTH({field}) BETWEEN 1 AND 240 '
            f'GROUP BY title HAVING COUNT(DISTINCT {field})=1', tuple(originals))}
    titles, queued, duplicates = {}, [], {}
    queued_ids = {}
    reused = local = 0
    for row in rows:
        ident, title = row['id'], row['title']
        if ident in separate_ids:
            queued.append(row)
        elif title in saved:
            titles[ident] = saved[title]
            reused += 1
        elif translated := local_title(title, lang):
            titles[ident] = translated
            local += 1
        elif title in queued_ids:
            duplicates[ident] = queued_ids[title]
        else:
            queued_ids[title] = ident
            queued.append(row)
    return titles, queued, duplicates, reused, local
