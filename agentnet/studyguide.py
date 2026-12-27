"""The shared task: turn source material into a study guide with a quiz.

This file holds the rules for good work. The network uses them as a referee, so
neither the worker nor the client decides whether a job was done properly.

A quiz item is a dict: source (sentence number), explanation, question, answer.
"""
from __future__ import annotations

import re

STOPWORDS = set(
    "a an and are as at because by called during for from in inside into is it its later mainly much of on or "
    "overall that the them then these they this through to up use uses very was which while with also need "
    "next one place takes take happen reaches".split()
)


def sentences_of(material: str) -> list[str]:
    body = " ".join(line for line in material.splitlines() if not line.startswith("#"))
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", body) if s.strip()]


def words_of(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def key_words(text: str) -> list[str]:
    return [w for w in words_of(text) if w not in STOPWORDS and len(w) > 2]


def mentions(text: str, phrase: str) -> bool:
    return f" {' '.join(words_of(phrase))} " in f" {' '.join(words_of(text))} "


def item_problems(item: dict, sentences: list[str]) -> list[str]:
    """Faults a program can prove. Anything subtler is left to the checking agent."""
    number = item["source"]
    if type(number) is not int or not 0 <= number < len(sentences):
        return ["cites a sentence that does not exist"]
    source, problems = sentences[number], []
    if not words_of(item["answer"]) or not mentions(source, item["answer"]):
        problems.append("the answer is not in the cited sentence")
    elif mentions(item["question"], item["answer"]):
        problems.append("the question gives away its own answer")
    if not words_of(item["question"]):
        problems.append("the question is empty")
    if len(set(key_words(item["explanation"])) & set(key_words(source))) < 2:
        problems.append("the explanation does not match the cited sentence")
    invented = set(re.findall(r"\d+", item["explanation"])) - set(re.findall(r"\d+", source))
    if invented:
        problems.append(f"the explanation adds a number: {', '.join(sorted(invented))}")
    return problems


def judge_research(task: dict, result: dict) -> list[str]:
    sentences, claims = sentences_of(task["material"]), result["claims"]
    problems = []
    if len({claim["source"] for claim in claims}) < task["count"]:
        problems.append(f"fewer than {task['count']} different facts")
    for claim in claims:
        number = claim["source"]
        real = type(number) is int and 0 <= number < len(sentences) and claim["text"] == sentences[number]
        if not real:
            problems.append(f"a quote is not in the source: \"{claim['text'][:70]}\"")
    return problems


def judge_check(task: dict, result: dict) -> list[str]:
    """Catch a checker that waves everything through or skips items."""
    sentences = sentences_of(task["material"])
    findings = {f["item"]: f for f in result["findings"]}
    problems = []
    for number, item in enumerate(task["items"]):
        finding = findings.get(number)
        if finding is None:
            problems.append(f"item {number + 1} was not checked")
        elif finding["ok"] and item_problems(item, sentences):
            problems.append(f"item {number + 1} was passed but is faulty")
        elif not finding["ok"] and not finding["reason"]:
            problems.append(f"item {number + 1} was failed without a reason")
    return problems


def judge_guide(task: dict, result: dict) -> list[str]:
    sentences, items = sentences_of(task["material"]), result["items"]
    problems = []
    if len({item["source"] for item in items}) < task["count"]:
        problems.append(f"fewer than {task['count']} different quiz items")
    for number, item in enumerate(items):
        problems += [f"item {number + 1}: {p}" for p in item_problems(item, sentences)]
    return problems


REFEREES = {"research": judge_research, "check": judge_check, "write": judge_guide}


def to_markdown(guide: dict) -> str:
    lines = [f"# Study guide: {guide['topic']}", "", "## Key ideas", ""]
    lines += [f"{n}. {item['explanation']}" for n, item in enumerate(guide["items"], 1)]
    lines += ["", "## Quiz", ""]
    lines += [f"{n}. {item['question']}" for n, item in enumerate(guide["items"], 1)]
    lines += ["", "## Answers", ""]
    lines += [f"{n}. {item['answer']}" for n, item in enumerate(guide["items"], 1)]
    return "\n".join(lines) + "\n"
