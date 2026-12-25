"""Ordinary conversation with the small AI on this computer, for questions that are not about finding comics.

search.py answers everything about the library itself, because the AI would make things up there.
"""
import ast
from datetime import datetime
import json
import operator
import re
import threading
import urllib.request

from . import chat

GUIDE = '''You are the assistant in Dokusha, a comic reader. You run on the person's own computer, without internet.
Answer any question on any subject: facts, explanations, ideas, writing, maths, translation, advice, or just talking.
Give the answer first, in plain, friendly words. Use one to four sentences, unless the person asks for something longer. No markdown.
If you do not know something, or it may have changed since you were trained, say so instead of guessing.
You cannot open, change, move or delete anything, and you do not see the person's comics. Never claim that you did, and never say which comics they have. To find those they can ask, for example, "comics by Kuro under 40 pages".
Now it is {now}.'''
# Starts like a question to a person
OPEN = (r"^\W*(?:(?:hey|hi|hello|ok|okay|so|and|but|well|please|also|then|now)\W+)*(?:what|who|whom|whose|why|how|when|where|which|is|are|was|were|am|do|does|did|can|could|would|should|will|has|"
        r"tell me|teach me|help me|give me|explain|describe|define|write|translate|summari[sz]e|calculate|solve|imagine|let'?s|i'?m|i am|i feel|my|you)\b")
# About the person's own comics, or something only the rest of this program can do
OWN = (r"\b(?:comics?|librar(?:y|ies)|collection|(?:sub)?folders?|files?|shelf|shelves|dokusha|tagged|untagged|bookmarks?|duplicates?|one-?offs?|singles)\b|"
       r"\b(?:do|did|have|had) (?:i|we) (?:have|own|got|read)\b|\bhave (?:i|we)\b|\bi (?:have|own|got)\b|\bshow me\b|\bfind me\b|\bmy (?:manga|books|series|tags|authors)\b|\bmissing (?:from|in|chapters?|volumes?)\b|\bhere\b|\brenam|\b(?:to read|like reading|read next)\b")
# Never a search, whatever words are in it
ALWAYS = (r"^\W*(?:who|what|how) are you\b|^\W*how(?:'?s| is) it going\b|^\W*are you (?!sure)\w+|^\W*do you (?:like|think|know|speak|believe|want|ever|dream)\b|\bbetter than\b|^\W*tell me an? \w+|"
          r"\bwhat (?:does|do|did) .+ mean\b|\bmeaning of\b|^\W*what (?:time|day|date|year) is\b|^\W*what is (?:love|life)\b")
SUM = r"^\W*(?:(?:what'?s|what is|calculate|solve|how much is)\s+)?([\d\s.,+*/x×÷^()-]*\d[\d\s.,+*/x×÷^()-]*)[=?\s]*$"
DO = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.USub: operator.neg}
KEEP = 8                 # messages the AI is reminded of


def about_life(question, new, talking):
    """Is this for the AI, and not a question about the library? new is what search.py made of it."""
    if re.search(OWN, question, re.I) or re.match(chat.CHANGE, question, re.I) or question in chat.BUTTONS:
        return False
    if re.search(ALWAYS, question, re.I):
        return True
    if talking and re.match(OPEN, question, re.I) and re.search(r'\b(?:it|its|he|she|they|them|that|this|those)\b', question, re.I):
        return True
    if not (new.parts or new.do or new.name or new.everything):
        return talking or bool(re.match(OPEN, question, re.I)) and (bool(new.unknown) or len(question.split()) > 2)
    return bool(new.unknown and re.match(OPEN, question, re.I))


def worked_out(question):
    """The answer to a plain sum, which a small AI often gets wrong. None if it is not one."""
    found = re.match(SUM, question, re.I)
    if not found or not re.search(r'\d\s*[+*/x×÷-]\s*[\d(-]', found[1]):
        return None

    def value(node):
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.UnaryOp):
            return DO[type(node.op)](value(node.operand))
        return DO[type(node.op)](value(node.left), value(node.right))
    try:
        told = value(ast.parse(re.sub(r'(?<=\d),(?=\d{3})', '', found[1]).replace('x', '*').replace('×', '*').replace('÷', '/').strip(), mode='eval').body)
        return f'{round(told, 6):,}'.removesuffix('.0')
    except (SyntaxError, KeyError, TypeError, ZeroDivisionError, OverflowError):
        return None


def awake():
    try:
        chat.OPENER.open('http://127.0.0.1:11434/api/version', timeout=3).close()
        return True
    except OSError:
        return False


class Talk:
    """What was said, and the answer that is being written."""

    def __init__(self):
        self.change = threading.Condition()
        self.said, self.turn = [], 0
        self.text, self.done, self.failed = '', True, False

    def forget(self):
        with self.change:
            self.said, self.turn = [], self.turn + 1          # an answer still being written goes nowhere
            self.done = True

    def ask(self, question):
        with self.change:
            self.turn += 1
            self.said = [*self.said, {'role': 'user', 'content': question}][-KEEP:]
            self.text, self.done, self.failed = '', False, False
            threading.Thread(target=self.write, args=(self.turn, list(self.said)), daemon=True).start()

    def write(self, turn, said):
        guide = {'role': 'system', 'content': GUIDE.format(now=datetime.now().strftime('%A %d %B %Y, %H:%M'))}
        body = {'model': chat.MODEL, 'messages': [guide, *said], 'keep_alive': '30m', 'options': {'temperature': 0.4, 'num_predict': 600}}
        failed = False
        try:
            request = urllib.request.Request(chat.API, json.dumps(body).encode(), {'Content-Type': 'application/json'})
            with chat.OPENER.open(request, timeout=240) as lines:
                for line in lines:
                    with self.change:
                        if turn != self.turn:
                            return
                        self.text += json.loads(line)['message']['content']
                        self.change.notify_all()
        except (OSError, ValueError, KeyError):
            failed = True
        with self.change:
            if turn == self.turn:
                self.text, self.done, self.failed = self.text.strip(), True, failed or not self.text.strip()
                if self.text:
                    self.said.append({'role': 'assistant', 'content': self.text})
                else:
                    self.said.pop()
                self.change.notify_all()

    def so_far(self, seen):
        """The answer up to now. Waits a moment for more than the `seen` letters the page has."""
        with self.change:
            self.change.wait_for(lambda: self.done or len(self.text) > seen, 2)
            return {'text': self.text, 'done': self.done, 'failed': self.failed}
