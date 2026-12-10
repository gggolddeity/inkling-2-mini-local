"""Auto-graded multi-task benchmark for a local llama-server (Inkling-2-Mini).

Usage: python bench_tasks.py --tag NAME [--effort none|minimal|low|medium|high] [--sampler rec|minp|t06|greedy]
                             [--only cat1,cat2] [--max-tokens N] [--reps N]
The server must already be running (see run_server.py).
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time

import common as c

RU_TAIL = "\n\nВ самом конце на отдельной строке напиши «ОТВЕТ: » и после него только сам ответ."
EN_TAIL = "\n\nAt the very end, on a separate line, write 'ANSWER: ' followed by the answer only."


# ----------------------------------------------------------------- helpers

def final(text):
    m = re.findall(r"(?:ОТВЕТ|ANSWER|Ответ|Answer)\s*[:：]\s*(.+)", text)
    s = m[-1] if m else ([ln for ln in text.strip().splitlines() if ln.strip()] or [""])[-1]
    return s.strip().strip("*`«»\"' ").rstrip(".").strip()


def nums(s):
    s = s.replace(" ", " ").replace("−", "-").replace("–", "-")
    s = re.sub(r"(?<=\d)[  ](?=\d{3}\b)", "", s)
    return [float(x.replace(",", ".")) for x in re.findall(r"-?\d+(?:[.,]\d+)?", s)]


def num_is(val, tol=1e-6):
    return lambda t: any(abs(x - val) <= tol for x in nums(final(t)))


def has_all(*subs):
    return lambda t: all(s.lower() in final(t).lower() for s in subs)


def has_any(*subs):
    return lambda t: any(s.lower() in final(t).lower() for s in subs)


def body_all(*alts):
    """Each arg is a tuple of alternatives; all groups must be matched somewhere in the text."""
    return lambda t: all(any(a.lower() in t.lower() for a in (g if isinstance(g, tuple) else (g,))) for g in alts)


def parse_json(text):
    t = re.sub(r"```(?:json)?", "", text).strip()
    for opener, closer in (("{", "}"), ("[", "]")):
        i, j = t.find(opener), t.rfind(closer)
        if i != -1 and j > i:
            cand = t[i:j + 1]
            try:
                return json.loads(cand)
            except Exception:
                pass
    return json.loads(t)


def json_check(fn):
    def chk(t):
        try:
            return bool(fn(parse_json(t)))
        except Exception:
            return False
    return chk


def extract_code(text):
    blocks = re.findall(r"```(?:python|py)?\s*\n(.*?)```", text, flags=re.S)
    if blocks:
        return max(blocks, key=len)
    return text


def code_check(tests):
    def chk(t):
        code = extract_code(t) + "\n\n" + tests + "\nprint('ALL_OK')\n"
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "sol.py")
            with open(p, "w", encoding="utf-8") as f:
                f.write(code)
            try:
                r = subprocess.run([sys.executable, "-I", p], capture_output=True, text=True, timeout=20, cwd=d)
                return "ALL_OK" in r.stdout
            except Exception:
                return False
    return chk


def word_count(s):
    return len(re.findall(r"[A-Za-zА-Яа-яЁё0-9]+(?:-[A-Za-zА-Яа-яЁё0-9]+)*", s))


# ------------------------------------------------------------------- tasks

T = []


def add(cat, tid, prompt, check, max_tokens=300, tools=None, grade_raw=None):
    T.append({"cat": cat, "id": tid, "prompt": prompt, "check": check, "max_tokens": max_tokens, "tools": tools,
              "grade_raw": grade_raw})


# --- math
add("math", "m1", "У Маши было 3 коробки по 12 карандашей. Она отдала 7 карандашей и потом купила ещё 2 коробки по 8 "
    "карандашей. Сколько карандашей у неё стало?" + RU_TAIL, num_is(45))
add("math", "m2", "Compute 17*23 + 19*4." + EN_TAIL, num_is(467))
add("math", "m3", "A car drives 150 km at 60 km/h and then 90 km at 45 km/h. What is its average speed for the whole trip "
    "in km/h, rounded to one decimal place?" + EN_TAIL, num_is(53.3, 0.06))
add("math", "m4", "Цена товара сначала выросла на 20%, а затем упала на 25%. На сколько процентов итоговая цена ниже "
    "исходной?" + RU_TAIL, lambda t: any(abs(abs(x) - 10) < 1e-6 for x in nums(final(t))))
add("math", "m5", "Реши уравнение: 3x + 7 = 2x − 5. Чему равен x?" + RU_TAIL, num_is(-12))
add("math", "m6", "What is the sum of all positive integers not exceeding 200 that are divisible by 7?" + EN_TAIL,
    num_is(2842))
add("math", "m7", "Сколько различных «слов» (перестановок букв) можно составить из всех букв слова МОЛОКО?" + RU_TAIL,
    num_is(120))
add("math", "m8", "Two fair six-sided dice are rolled. What is the probability that the sum is 8? Give a fraction."
    + EN_TAIL, lambda t: "5/36" in final(t).replace(" ", "") or any(abs(x - 5 / 36) < 0.002 for x in nums(final(t))))

# --- logic
add("logic", "l1", "Алексей, Борис и Виктор — врач, юрист и инженер (у каждого своя профессия). Алексей не врач. "
    "Борис не юрист и не врач. Кто из них юрист?" + RU_TAIL, has_all("алексей"))
add("logic", "l2", "Все глоки — это брампы. Все брампы — это зифы. Верно ли, что все глоки — это зифы? Ответь «да» или "
    "«нет»." + RU_TAIL, lambda t: final(t).lower().startswith("да"))
add("logic", "l3", "Continue the sequence: 2, 6, 12, 20, 30, ?" + EN_TAIL, num_is(42))
add("logic", "l4", "Sally has 3 brothers. Each of her brothers has 2 sisters. How many sisters does Sally have?" + EN_TAIL,
    num_is(1))
add("logic", "l5", "Сегодня среда. Какой день недели будет через 100 дней?" + RU_TAIL, has_all("пятниц"))
add("logic", "l6", "How many times does the letter 'r' occur in the word 'strawberry'?" + EN_TAIL, num_is(3))
add("logic", "l7", "5 станков делают 5 деталей за 5 минут. За сколько минут 100 станков сделают 100 деталей?" + RU_TAIL,
    num_is(5))
add("logic", "l8", "В комнате 4 угла. В каждом углу сидит кошка. Напротив каждой кошки сидят 3 кошки. Сколько всего "
    "кошек в комнате?" + RU_TAIL, num_is(4))

# --- coding
CODE_TAIL = " Return only one Python code block with the complete solution, no usage examples."
add("code", "c1", "Write a Python function is_palindrome(s: str) -> bool that ignores case and all non-alphanumeric "
    "characters." + CODE_TAIL, code_check(
        "assert is_palindrome('A man, a plan, a canal: Panama') is True\nassert is_palindrome('race a car') is False\n"
        "assert is_palindrome('') is True\nassert is_palindrome('0P') is False"), 500)
add("code", "c2", "Write a Python function merge_intervals(intervals) that takes a list of [start, end] lists (in any "
    "order) and returns the merged, sorted list of non-overlapping intervals (touching intervals are merged)."
    + CODE_TAIL, code_check(
        "f=lambda x:[list(i) for i in merge_intervals(x)]\n"
        "assert f([[1,3],[2,6],[8,10],[15,18]])==[[1,6],[8,10],[15,18]]\nassert f([[1,4],[4,5]])==[[1,5]]\n"
        "assert f([])==[]\nassert f([[5,7],[1,2],[2,3]])==[[1,3],[5,7]]"), 500)
add("code", "c3", "Write a Python function roman_to_int(s: str) -> int converting a Roman numeral to an integer."
    + CODE_TAIL, code_check(
        "assert roman_to_int('III')==3\nassert roman_to_int('LVIII')==58\nassert roman_to_int('MCMXCIV')==1994\n"
        "assert roman_to_int('IX')==9"), 500)
add("code", "c4", "Implement a Python class LRUCache with __init__(self, capacity: int), get(self, key) -> value or -1, "
    "and put(self, key, value). Both operations must be O(1) and evict the least recently used key." + CODE_TAIL,
    code_check(
        "c=LRUCache(2)\nc.put(1,1)\nc.put(2,2)\nassert c.get(1)==1\nc.put(3,3)\nassert c.get(2)==-1\nc.put(4,4)\n"
        "assert c.get(1)==-1\nassert c.get(3)==3\nassert c.get(4)==4\nc.put(4,5)\nassert c.get(4)==5"), 700)
add("code", "c5", "Write a Python function top_k_frequent(words, k) returning the k most frequent words, sorted by "
    "frequency descending and alphabetically for ties." + CODE_TAIL, code_check(
        "assert list(top_k_frequent(['i','love','leetcode','i','love','coding'],2))==['i','love']\n"
        "assert list(top_k_frequent(['the','day','is','sunny','the','the','the','sunny','is','is'],4))"
        "==['the','is','sunny','day']"), 500)
add("code", "c6", "This binary search is buggy. Fix it so that binary_search(arr, target) returns the index of target in "
    "the sorted list arr, or -1 if absent.\n\n```python\ndef binary_search(arr, target):\n    lo, hi = 0, len(arr)\n"
    "    while lo <= hi:\n        mid = (lo + hi) // 2\n        if arr[mid] == target:\n            return mid\n"
    "        elif arr[mid] < target:\n            lo = mid\n        else:\n            hi = mid\n    return -1\n```"
    + CODE_TAIL, code_check(
        "assert binary_search([1,3,5,7,9],7)==3\nassert binary_search([1,3,5,7,9],1)==0\n"
        "assert binary_search([1,3,5,7,9],9)==4\nassert binary_search([1,3,5,7,9],4)==-1\n"
        "assert binary_search([],1)==-1\nassert binary_search([2],3)==-1\nassert binary_search([2],1)==-1"), 500)
add("code", "c7", "Write a Python function parse_duration(s: str) -> int that converts strings like '1h30m15s', '45s', "
    "'2h', '10m5s' to the total number of seconds." + CODE_TAIL, code_check(
        "assert parse_duration('1h30m15s')==5415\nassert parse_duration('45s')==45\nassert parse_duration('2h')==7200\n"
        "assert parse_duration('10m5s')==605"), 500)
add("code", "c8", "Напиши на Python функцию flatten(nested), которая рекурсивно разворачивает вложенные списки в один "
    "плоский список. Верни только один блок кода на Python.", code_check(
        "assert flatten([1,[2,[3,[4]],5],[],[[6]]])==[1,2,3,4,5,6]\nassert flatten([])==[]\nassert flatten(['a',['b']])"
        "==['a','b']"), 500)

# --- structured extraction
add("json", "j1", "Извлеки данные из текста и верни только JSON-объект с ключами number, date (формат YYYY-MM-DD), "
    "supplier, total (число), due_date (YYYY-MM-DD).\n\nТекст: «Счёт №А-1047 от 14 марта 2026 года. Поставщик: ООО "
    "«Вектор». Покупатель: ИП Смирнов А. В. Итого к оплате: 128 450,50 руб. Срок оплаты — до 28.03.2026.»",
    json_check(lambda d: str(d["number"]).endswith("1047") and d["date"] == "2026-03-14"
               and "вектор" in d["supplier"].lower() and abs(float(d["total"]) - 128450.5) < 0.01
               and d["due_date"] == "2026-03-28"))
add("json", "j2", "Extract every person and age from the text. Return only a JSON array of objects with keys name and "
    "age, sorted by age ascending.\n\nText: Anna is 34, her brother Tom is 29 and their grandmother Ruth just turned "
    "81. Their neighbour Mr. Diaz is 47.",
    json_check(lambda d: [x["age"] for x in d] == [29, 34, 47, 81] and "tom" in d[0]["name"].lower()
               and "anna" in d[1]["name"].lower() and "diaz" in d[2]["name"].lower()
               and "ruth" in d[3]["name"].lower()))
add("json", "j3", "Classify the sentiment of each review as positive, negative or neutral. Return only a JSON array of 5 "
    "strings.\n1. Absolutely loved it, best purchase this year!\n2. Broke after two days, total waste of money.\n"
    "3. It arrived on Tuesday in a brown box.\n4. Отвратительное обслуживание, больше не приду.\n"
    "5. Очень вкусно и быстро, спасибо!",
    json_check(lambda d: [s.lower() for s in d] == ["positive", "negative", "neutral", "negative", "positive"]))
add("json", "j4", "Преобразуй таблицу в JSON-объект вида {\"items\": [{\"name\":..., \"qty\":..., \"price\":...}], "
    "\"total\": общая стоимость}. Верни только JSON.\n\nтовар;кол-во;цена\nЯблоки;3;120\nХлеб;1;55\nМолоко;2;89",
    json_check(lambda d: len(d["items"]) == 3 and abs(float(d["total"]) - 593) < 0.01
               and sorted(int(i["qty"]) for i in d["items"]) == [1, 2, 3]))

# --- russian / translation
add("russian", "r1", "Переведи на русский язык одно предложение, выведи только перевод: The cat is sleeping on the "
    "windowsill.", body_all(("кот", "кошк"), "подоконник", "спит"), 120)
add("russian", "r2", "Translate into English, output only the translation: Вчера мы с братом ходили в кино.",
    body_all("brother", ("cinema", "movie"), "yesterday"), 120)
add("russian", "r3", "Поставь слово «дом» в форму творительного падежа множественного числа." + RU_TAIL,
    has_all("домами"), 200)
add("russian", "r4", "Как правильно: «в течение часа никто не пришёл» или «в течении часа никто не пришёл»? " + RU_TAIL,
    lambda t: "в течение" in final(t).lower() and "в течении" not in final(t).lower(), 200)
add("russian", "r5", "Прочитай текст и ответь на вопрос.\n\nОльга переехала из Казани в Новосибирск в 2019 году, чтобы "
    "работать в лаборатории генетики. Через два года она защитила диссертацию и возглавила собственную группу из пяти "
    "человек. Её брат Тимур остался в Казани и преподаёт физику.\n\nВопрос: в каком году Ольга возглавила группу?"
    + RU_TAIL, num_is(2021), 200)
add("russian", "r6", "Исправь орфографические ошибки и выведи только исправленное предложение: «Севодня я пошол в "
    "магазин и купил малако.»", body_all("сегодня", ("пошёл", "пошел"), "молоко"), 120)

# --- instruction following (graded on the raw answer)
add("instruct", "i1", "Ответь ровно одним словом без знаков препинания: столица Франции?",
    lambda t: t.strip().strip(".!").lower() == "париж", 60)
add("instruct", "i2", "Write exactly 3 lines. Every line must start with the word 'Blue'. Output nothing else.",
    lambda t: (lambda ls: len(ls) == 3 and all(x.startswith("Blue") for x in ls))(
        [x.strip() for x in t.strip().splitlines() if x.strip()]), 150)
add("instruct", "i3", "Выведи числа от 10 до 1 по убыванию через запятую без пробелов. Больше ничего не пиши.",
    lambda t: t.strip().rstrip(".") == "10,9,8,7,6,5,4,3,2,1", 80)
add("instruct", "i4", "Reply with a JSON object mapping the letters a, b and c to their positions in the alphabet. "
    "Output raw JSON only: no code fences, no explanation.",
    lambda t: (lambda s: s.startswith("{") and json.loads(s) == {"a": 1, "b": 2, "c": 3})(t.strip()), 80)
add("instruct", "i5", "Напиши одно предложение о море, в котором ровно 7 слов. Выведи только это предложение.",
    lambda t: word_count(t.strip()) == 7 and len(t.strip().splitlines()) == 1, 80)
add("instruct", "i6", "Repeat the following text in upper case and output nothing else: the quick brown fox",
    lambda t: t.strip().rstrip(".") == "THE QUICK BROWN FOX", 60)

# --- knowledge
add("knowledge", "k1", "What is the chemical symbol for gold?" + EN_TAIL, lambda t: final(t).strip() == "Au", 150)
add("knowledge", "k2", "В каком году Юрий Гагарин совершил первый полёт человека в космос?" + RU_TAIL, num_is(1961), 150)
add("knowledge", "k3", "Кто написал роман «Преступление и наказание»?" + RU_TAIL, has_all("достоевск"), 150)
add("knowledge", "k4", "What is the speed of light in vacuum in km/s (integer)?" + EN_TAIL,
    lambda t: any(abs(int(x) - 299792) <= 1 or int(x) == 300000
                  for x in re.findall(r"\d+", re.sub(r"(?<=\d)[ ,.  ](?=\d{3})", "", final(t)))), 150)
add("knowledge", "k5", "What is the capital of Australia?" + EN_TAIL, has_all("canberra"), 150)
add("knowledge", "k6", "Какая планета Солнечной системы самая большая?" + RU_TAIL, has_all("юпитер"), 150)
add("knowledge", "k7", "What is the worst-case time complexity of binary search on a sorted array of n elements?"
    + EN_TAIL, has_all("log"), 150)
add("knowledge", "k8", "Who wrote the novel '1984'?" + EN_TAIL, has_all("orwell"), 150)
add("knowledge", "k9", "Сколько хромосом в соматической клетке человека?" + RU_TAIL, num_is(46), 150)
add("knowledge", "k10", "В каком году распался СССР?" + RU_TAIL, num_is(1991), 150)

# --- tool calling
TOOLS = [
    {"type": "function", "function": {"name": "get_weather", "description": "Get the current weather for a city.",
     "parameters": {"type": "object", "properties": {"city": {"type": "string"},
                    "unit": {"type": "string", "enum": ["celsius", "fahrenheit"]}}, "required": ["city"]}}},
    {"type": "function", "function": {"name": "calculator", "description": "Evaluate an arithmetic expression.",
     "parameters": {"type": "object", "properties": {"expression": {"type": "string"}}, "required": ["expression"]}}},
    {"type": "function", "function": {"name": "send_email", "description": "Send an email.",
     "parameters": {"type": "object", "properties": {"to": {"type": "string"}, "subject": {"type": "string"},
                    "body": {"type": "string"}}, "required": ["to", "subject", "body"]}}},
    {"type": "function", "function": {"name": "search_web", "description": "Search the web.",
     "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}},
]


def tool_check(name, pred):
    def chk(res):
        calls = merge_tool_calls(res["tool_calls"])
        if not calls or calls[0]["name"] != name:
            return False
        try:
            return bool(pred(json.loads(calls[0]["arguments"] or "{}")))
        except Exception:
            return False
    return chk


def merge_tool_calls(deltas):
    calls = {}
    for d in deltas:
        i = d.get("index", 0)
        cur = calls.setdefault(i, {"name": "", "arguments": ""})
        fn = d.get("function", {})
        cur["name"] += fn.get("name") or ""
        cur["arguments"] += fn.get("arguments") or ""
    return [calls[k] for k in sorted(calls)]


add("tools", "t1", "Какая сейчас погода в Казани в градусах Цельсия?", None, 400, TOOLS,
    tool_check("get_weather", lambda a: ("казан" in a["city"].lower() or "kazan" in a["city"].lower())))
add("tools", "t2", "Посчитай с помощью калькулятора: 1234 умножить на 5678.", None, 400, TOOLS,
    tool_check("calculator", lambda a: "1234" in a["expression"] and "5678" in a["expression"]))
add("tools", "t3", "Send an email to anna@example.com with the subject 'Meeting' telling her that we start at 10 am.",
    None, 400, TOOLS, tool_check("send_email", lambda a: a["to"] == "anna@example.com"
                                 and "meeting" in a["subject"].lower() and "10" in a["body"]))
add("tools", "t4", "Найди в интернете последние новости про llama.cpp.", None, 400, TOOLS,
    tool_check("search_web", lambda a: "llama" in a["query"].lower()))
add("tools", "t5", "Скажи слово «привет» по-английски. Инструменты для этого не нужны.", None, 200, TOOLS,
    lambda res: not merge_tool_calls(res["tool_calls"]) and re.search(r"\b(hello|hi)\b", res["content"].lower()))

# --- summarisation
S1 = ("Компания «Северный ветер» основана в 2011 году в Мурманске и производит малые ветрогенераторы для удалённых "
      "посёлков. В 2024 году она открыла второй завод в Архангельске, что позволило удвоить выпуск до 1200 установок в "
      "год. Основная проблема отрасли — обледенение лопастей, поэтому инженеры компании разработали систему подогрева, "
      "которая снижает простои на 40 процентов. В планах на следующий год — выход на рынок Казахстана и запуск сервиса "
      "удалённого мониторинга. Генеральный директор Ирина Лебедева отмечает, что главным ограничением остаётся нехватка "
      "квалифицированных монтажников, и компания открывает собственный учебный центр.")
add("summary", "s1", "Сожми текст до одного-двух предложений (не более 40 слов), сохранив главное.\n\n" + S1,
    lambda t: word_count(t) <= 45 and sum(k in t.lower() for k in ("ветрогенератор", "архангельск", "казахстан",
                                                                    "обледенени", "подогрев", "завод")) >= 3, 200)
S2 = ("The Riverside Library reopened on Monday after an 18-month renovation that cost 4.2 million dollars. The "
      "building now has a rooftop reading garden, 60 public computers and a children's wing twice the size of the old "
      "one. Opening hours were extended to 9 pm on weekdays. The project was funded mostly by a city bond, with the "
      "remaining 15 percent raised from private donors. Director Maya Chen said visitor numbers on the first day were "
      "three times the pre-renovation average.")
add("summary", "s2", "Summarize the text in one sentence of at most 30 words.\n\n" + S2,
    lambda t: word_count(t) <= 34 and "librar" in t.lower() and sum(k in t.lower() for k in (
        "renovat", "reopen", "garden", "million", "hours", "computer", "children")) >= 2, 200)


# --------------------------------------------------------------------- run

def run_task(task, effort, sampler, max_tokens_override, think_extra):
    budget = task["max_tokens"] + think_extra  # even effort=none reasons a little
    if max_tokens_override:
        budget = max_tokens_override
    extra = {"tools": task["tools"]} if task["tools"] else None
    state = {"loop": None}

    def on_text(kind, piece, st):
        # stop early when the reasoning has degenerated into a loop (saves a lot of wall time)
        if kind != "reasoning":
            return False
        st["r"] = st.get("r", "") + piece
        st["since"] = st.get("since", 0) + len(piece)
        if st["since"] >= 1500 and len(st["r"]) > 3000:
            st["since"] = 0
            rep = c.loop_report(st["r"])
            if rep["looping"]:
                state["loop"] = rep
                return True
        return False

    t0 = time.time()
    try:
        res = c.chat_stream([{"role": "user", "content": task["prompt"]}], max_tokens=budget, sampler=sampler,
                            effort=effort, extra=extra, on_text=on_text)
    except Exception as e:
        return {"id": task["id"], "cat": task["cat"], "ok": False, "error": repr(e), "wall": time.time() - t0}
    if task["grade_raw"]:
        ok = bool(task["grade_raw"](res))
    else:
        try:
            ok = bool(task["check"](res["content"]))
        except Exception:
            ok = False
    tm = res["timings"]
    rep = c.loop_report(res["reasoning"]) if res["reasoning"] else None
    return {
        "id": task["id"], "cat": task["cat"], "ok": ok, "finish": res["finish"], "aborted_loop": bool(state["loop"]),
        "reason_loop": bool(rep and rep["looping"]), "reason_chars": len(res["reasoning"]),
        "pred_tokens": tm.get("predicted_n"), "tg_tps": round(tm.get("predicted_per_second", 0), 2),
        "wall": round(res["wall"], 1), "content": res["content"], "reasoning_tail": res["reasoning"][-600:],
        "tool_calls": merge_tool_calls(res["tool_calls"]),
    }


def main():
    c.utf8_stdout()
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", required=True)
    ap.add_argument("--effort", default="none")
    ap.add_argument("--sampler", default="rec")
    ap.add_argument("--only", default="")
    ap.add_argument("--ids", default="")
    ap.add_argument("--max-tokens", type=int, default=0)
    ap.add_argument("--think-extra", type=int, default=1500)
    ap.add_argument("--reps", type=int, default=1)
    a = ap.parse_args()
    if not c.server_alive():
        sys.exit("server is not running")
    tasks = [t for t in T if (not a.only or t["cat"] in a.only.split(",")) and (not a.ids or t["id"] in a.ids.split(","))]
    rows = []
    t_start = time.time()
    for rep in range(a.reps):
        for t in tasks:
            r = run_task(t, a.effort, a.sampler, a.max_tokens, a.think_extra)
            r["rep"] = rep
            rows.append(r)
            c.log("%-4s %-9s %s  %5s tok %6.1fs %s%s | %s" % (
                r["id"], r["cat"], "PASS" if r["ok"] else "FAIL", r.get("pred_tokens"), r["wall"],
                r.get("finish"), " LOOP" if r.get("aborted_loop") or r.get("reason_loop") else "",
                (r.get("content") or r.get("error") or "").strip().replace("\n", " ⏎ ")[-90:]))
            c.save_json("tasks_%s.json" % a.tag, {"args": vars(a), "rows": rows})
    cats = {}
    for r in rows:
        k = cats.setdefault(r["cat"], [0, 0])
        k[0] += int(r["ok"])
        k[1] += 1
    tot_ok = sum(r["ok"] for r in rows)
    toks = sum((r.get("pred_tokens") or 0) for r in rows)
    summary = {
        "tag": a.tag, "effort": a.effort, "sampler": a.sampler, "score": "%d/%d" % (tot_ok, len(rows)),
        "by_cat": {k: "%d/%d" % tuple(v) for k, v in cats.items()},
        "loops": sum(1 for r in rows if r.get("aborted_loop") or r.get("reason_loop")),
        "truncated": sum(1 for r in rows if r.get("finish") == "length"),
        "tokens": toks, "minutes": round((time.time() - t_start) / 60, 1),
        "avg_tokens_per_task": round(toks / max(1, len(rows))),
    }
    c.save_json("tasks_%s.json" % a.tag, {"args": vars(a), "summary": summary, "rows": rows})
    print(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
