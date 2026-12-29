"""Bounded, model-directed tool loop using replaceable local pilot adapters."""

from dataclasses import asdict, replace
import json
import re
import time

from ..interpretation.dialogue import TITLES, job_loss_followup, resolve_service
from ..interpretation.interpreter import detect_matters
from ..kg.reference import discover_graph, graph_references
from ..retrieval.discovery import rerank
from ..retrieval.foshan import district_name, region_codes, stated_region
from ..retrieval.guides import REGION_CODE
from .dialogue import SCHEMAS, TOOLS, composition, conversational, discovery_plan, plan_calls, prompt, render
from .eligibility import process as process_eligibility
from .provider import ProviderError
from .selection import candidates
from .workflow import ASK_MATTER, Case, Decision, Session, Turn, pending_case, social_reply, update_case


TOOL_LABELS = {
    "list_services": "本地办事目录",
    "understand_question": "核对事项与用户事实",
    "evaluate_case": "条件与材料查询 · 知识图谱",
    "retrieve_evidence": "指南原文 · 本地快照",
    "search_foshan": "佛山办事资料检索 · RAG",
    "graph_references": "办事指南字段查询 · KG",
}


def encode_state(state):
    return {"cases": [asdict(case) for case in state.cases.values()],
            "active": list(state.active) if state.active else None,
            "ambiguous_text": state.ambiguous_text, "ambiguous_candidates": list(state.ambiguous_candidates),
            "lookup_matter": state.lookup_matter, "lookup_text": state.lookup_text, "lookup_region": state.lookup_region,
            "preferred_region": state.preferred_region, "discovery": state.discovery,
            "needs": list(state.needs), "discovery_goal": state.discovery_goal,
            "focus": state.focus, "statements": list(state.statements),
            "pending_condition": state.pending_condition, "responses": list(state.responses)}


def decode_state(value):
    if not value:
        return Session()
    cases = {(case["matter"], case["subject"]): Case(**case) for case in value["cases"]}
    return Session(
        cases=cases, active=tuple(value["active"]) if value["active"] else None,
        ambiguous_text=value.get("ambiguous_text", ""), ambiguous_candidates=tuple(value.get("ambiguous_candidates", [])),
        lookup_matter=value.get("lookup_matter", ""), lookup_text=value.get("lookup_text", ""),
        lookup_region=value.get("lookup_region", ""), preferred_region=value.get("preferred_region", ""),
        discovery=value.get("discovery", False), needs=tuple(value.get("needs", ())),
        discovery_goal=value.get("discovery_goal", ""), pending_condition=value.get("pending_condition", ""),
        focus=value.get("focus", ""), statements=tuple(tuple(pair) for pair in value.get("statements", ())),
        responses=tuple(tuple(pair) for pair in value.get("responses", ())),
    )


def turn_data(turn):
    return {"action": turn.action, "reply": turn.reply,
            "case": asdict(turn.case) if turn.case else None,
            "sources": [asdict(item) for item in turn.evidence],
            "decision": asdict(turn.decision) if turn.decision else None,
            "runtime_state": encode_state(turn.state)}


def open_question(text):
    return bool(re.search(r"有什么|有哪些|哪些.*(?:领|办)|还能领|同时|一起办|分别|一并|都能领", text))


class ToolContext:
    def __init__(self, workflow, state, text, corpus=None):
        self.workflow, self.state, self.text = workflow, state, text
        self.corpus = corpus
        self.hits = None
        self.graph_hits = None
        self.unavailable = False
        self.rewrite = ""
        self.reference_request = False
        self.open_request = False
        self.parsed = None
        self.case = None
        self.assessment = None
        self.evidence = None
        self.scope = ""

    def catalog(self, region):
        titles = dict(TITLES)
        if self.corpus and hasattr(self.corpus, "catalog"):
            titles = {**self.corpus.catalog(region), **titles}
        return titles

    def prepare_discovery(self, arguments):
        if not hasattr(self.corpus, "discover"):
            return False
        state, text = self.state, self.text
        broad = open_question(text)
        parts = re.split(r"和|以及|还有|、|，|同时|还想|另外", text)
        multiple = len({matches for part in parts if (matches := detect_matters(part)[0])}) > 1
        if stated_region(text) and not state.discovery:
            return False
        explicit = detect_matters(text)[0]
        # A tool suggestion must not bypass an applicable, pinned personal check.
        if (not broad and not multiple and not state.pending_condition and
                ((len(explicit) == 1 and explicit[0] in self.workflow.supported)
                 or (state.active and not explicit and self.parsed.facts))):
            return False
        if not multiple and len(explicit) > 1:
            return False
        codes = region_codes(text)
        followup = state.discovery and (stated_region(text) or re.match(
            r"^(那|还要|需要|可以|多久|几天|怎么|去哪|要什么|多少钱|材料|费用|条件|时限)", text))
        region = codes[0] if len(codes) == 1 else state.preferred_region
        continuation = arguments.get("continuation")
        if continuation:
            followup = state.discovery and continuation == "continue"
        elif state.pending_condition and not explicit:
            followup = True
        if followup and not codes:
            region = state.lookup_region or region
        # Preserve pending answers and rule checks unless the question actually
        # names a new indexed service or asks for a wider search.
        continuing = state.ambiguous_candidates or state.active or state.lookup_matter
        rewritten = not explicit and self.reference_request and arguments.get("query") and not arguments.get("matter_id")
        goal = arguments.get("goal") or self.parsed.goal
        personal = goal == "eligibility" and not set(explicit or self.parsed.candidates) & set(self.workflow.supported)
        if not (broad or multiple or self.open_request or explicit == ("other",) or rewritten or personal or followup):
            if explicit or continuing:
                try:
                    if not hasattr(self.corpus, "catalog"):
                        return False
                    titles = self.corpus.catalog(region)
                except OSError:
                    return False
                if not any(key not in TITLES and title and title in text for key, title in titles.items()):
                    return False
        prior = state.lookup_text[-400:] if followup else ""
        rewrite = arguments.get("query", "")
        if set(region_codes(rewrite)) - {region}:
            rewrite = ""
        query = " ".join(dict.fromkeys(filter(None, (prior, text, rewrite))))
        needs = tuple(dict.fromkeys(n.strip() for n in arguments.get("needs", ()) if not region_codes(n)))
        responses = ()
        if followup:
            needs = state.needs or needs
            goal = state.discovery_goal or goal
            if region == state.lookup_region:
                responses = state.responses
                if state.pending_condition and not stated_region(text):
                    responses = (*responses, (state.pending_condition, text))[-8:]
        if not needs and personal and not (broad or multiple) and len(explicit) == 1 and explicit[0] in TITLES:
            needs = (TITLES[explicit[0]],)
        focus = arguments.get("focus", "").strip()
        if (not 2 <= len(focus) <= 24 or focus not in text or focus in {"条件", "资格", "申请条件", "申请资格"}
                or any(focus in need for need in needs) and not re.search(r"只问|仅问|单看|单独", text)):
            focus = ""
        statements = ()
        if goal == "eligibility":
            if followup and region == state.lookup_region:
                # Answering one question does not narrow an ongoing full assessment.
                focus = state.focus
                statements = state.statements
            if not stated_region(text):
                statements = (*statements, (state.pending_condition if statements else "", text))[-16:]
        self.state = Session(state.cases, lookup_region=region, lookup_text=query,
                             focus=focus, statements=statements,
                             preferred_region=state.preferred_region, discovery=True, needs=needs,
                             discovery_goal=goal or "", responses=responses)
        self.scope = "clarify_region" if len(codes) > 1 else "discovery"
        return True

    def call(self, name, arguments=None):
        if name == "list_services":
            self.scope = "capabilities"
            region = self.state.preferred_region
            topics = set(self.corpus.topics_for_region(region)) if self.corpus else set()
            if region in ("", REGION_CODE):
                topics.update(self.workflow.supported)
            self.parsed = self.workflow.interpret_current(self.text, self.state)
            titles = self.catalog(region)
            return {"region": district_name(region) or "佛山", "topics": {
                key: titles[key] for key in sorted(topics) if key in titles}}

        if name == "understand_question":
            self.case, self.assessment, self.evidence, self.scope, self.hits = None, None, None, "", None
            self.graph_hits = None
            active = self.state.cases.get(self.state.active) if self.state.active else None
            selected_region = stated_region(self.text) if not (active and active.pending) else ""
            if selected_region:
                self.state = replace(self.state, preferred_region=selected_region)
            arguments = dict(arguments or {})
            if arguments.get("matter_id") not in TITLES:
                arguments.pop("matter_id", None)
            parsed = resolve_service(self.workflow, self.state, self.text, arguments)
            self.parsed = parsed
            if arguments and parsed.query == arguments.get("query"):
                self.rewrite = parsed.query
            if ((not parsed.dialogue_act or (self.state.discovery and selected_region))
                    and self.prepare_discovery(arguments)):
                return {"status": self.scope, "region_code": self.state.lookup_region}
            if parsed.dialogue_act:
                self.scope = "capabilities" if parsed.dialogue_act in {"capabilities", "coverage_followup"} else "social"
                return {"status": self.scope, "dialogue_act": parsed.dialogue_act}
            candidates = parsed.candidates
            if len(candidates) > 1:
                self.scope = "matter_unclear"
                self.state = replace(self.state, ambiguous_text=self.text, ambiguous_candidates=candidates)
                return {"status": "clarify_matter", "interpretation": asdict(parsed),
                        "question": parsed.matter_question or "请先确认办理事项。"}
            if not candidates and self.state.ambiguous_text:
                self.scope = "matter_unclear"
                return {"status": "clarify_matter", "question": "请先确认您要咨询的办理事项。"}
            matter = candidates[0] if candidates else (active.matter if active else self.state.lookup_matter)
            if matter and self.prepare_lookup(matter):
                return {"status": self.scope, "matter": matter, "region_code": self.state.lookup_region}
            if not matter and selected_region:
                self.scope = "capabilities"
                return {"status": self.scope, "region_code": selected_region}
            if not matter:
                self.scope = "matter_unclear"
                return {"status": "clarify_matter", "question": ASK_MATTER}
            if matter not in self.workflow.supported:
                self.scope = "unsupported"
                return {"status": "unsupported", "matter": matter}
            subject = parsed.subject
            if subject is None:
                subject = active.subject if active and active.matter == matter else next(
                    (key[1] for key in reversed(self.state.cases) if key[0] == matter), "self",
                )
            key = (matter, subject)
            case = self.state.cases.get(key, Case(matter, subject))
            prior = None
            if self.state.ambiguous_text and matter in self.state.ambiguous_candidates:
                prior = self.workflow.interpret_turn(self.state.ambiguous_text, case)
            self.case = update_case(case, parsed, prior, self.text)
            cases = dict(self.state.cases)
            cases[key] = self.case
            self.state = Session(cases, key, preferred_region=self.state.preferred_region)
            return {"status": "ok", "interpretation": asdict(parsed), "case": asdict(self.case)}
        if self.scope == "discovery" and name in ("graph_references", "search_foshan"):
            query, region = self.state.lookup_text, self.state.lookup_region
            needs = self.state.needs
            goal = self.state.discovery_goal
            try:
                def retrieve(phrase):
                    if name == "graph_references":
                        return discover_graph(phrase, region, goal)
                    return self.corpus.discover(phrase, region)
                if needs:
                    groups = [(need, retrieve(need)) for need in needs]
                    hits = rerank(groups, self.catalog(region), goal)
                else:
                    hits = retrieve(query)
            except OSError:
                self.unavailable = True
                hits = ()
            if name == "graph_references":
                self.graph_hits = hits
            else:
                if self.graph_hits:
                    seen = {(h.matter, h.region, h.text.strip()) for h in self.graph_hits}
                    hits = tuple(h for h in hits if (h.matter, h.region, h.text.removeprefix("受理条件").strip()) not in seen)
                self.hits = hits
            return {"status": "ok" if hits else "no_match", "needs": list(needs),
                    "sources": [asdict(h) for h in hits]}
        if name == "graph_references":
            question = self.state.lookup_text if stated_region(self.text) else self.text
            self.graph_hits = graph_references(self.state.lookup_matter, self.state.lookup_region,
                                               question, self.parsed.goal)
            return {"status": "ok" if self.graph_hits else "no_match",
                    "sources": [asdict(hit) for hit in self.graph_hits]}
        if name == "search_foshan":
            if self.case:
                matter, region = self.case.matter, REGION_CODE
                rewrite = self.rewrite if not (set(region_codes(self.rewrite)) - {region}) else ""
                query = " ".join(filter(None, (TITLES[matter], rewrite, self.text)))
            elif self.scope == "lookup":
                matter, region, query = self.state.lookup_matter, self.state.lookup_region, self.state.lookup_text
            else:
                return {"error": "请先确认需检索的事项和地区。"}
            if self.hits is None:
                try:
                    found = self.corpus.search(matter, query, region) if self.corpus else ()
                except OSError:
                    self.unavailable = True
                    found = ()
                expected = "佛山市" if region == "440600" else "佛山市" + district_name(region)
                self.hits = tuple(h for h in found if h.matter == matter and h.region == expected
                                  and h.text.strip() and h.url.startswith("https://") and h.source_id)
            if self.unavailable:
                return {"error": "检索库暂时不可用。"}
            return {"status": "ok" if self.hits else "no_match", "sources": [asdict(hit) for hit in self.hits]}
        if name == "evaluate_case":
            if self.case is None:
                return {"error": "请先使用 understand_question 确认事项；歧义事项应先向用户澄清。"}
            self.assessment = self.workflow.evaluate_case(self.case)
            self.evidence = None
            return {"status": "ok", "assessment": asdict(self.assessment),
                    "next": "使用 retrieve_evidence 取回原文后，按关键缺项追问或回答。"}
        if name == "retrieve_evidence":
            if self.assessment is None:
                return {"error": "请先使用 evaluate_case 获取本轮规则与原文位置。"}
            refs = self.assessment.references
            matter = self.case.matter
            version = self.workflow.supported[matter]
            try:
                hits = self.workflow.evidence_for(self.case, self.parsed.query or self.text, self.assessment, self.corpus)
            except OSError:
                # A failed optional PostgreSQL annotation must not hide pinned evidence.
                hits = self.workflow.evidence_for(self.case, self.text, self.assessment)
                self.unavailable = True
            self.evidence = tuple(item for item in hits if item.matter == matter and item.version == version
                                  and item.lines in refs and item.url and item.text.strip())
            return {"status": "ok", "evidence": [dict(asdict(item), citation=f"E{number}")
                    for number, item in enumerate(self.evidence, 1)],
                    "missing_references": [asdict(ref) for ref in sorted(refs - {item.lines for item in self.evidence})]}
        return {"error": "工具未注册，请使用已列出的工具。"}

    def prepare_lookup(self, matter):
        pending_question = self.state.ambiguous_text if matter in self.state.ambiguous_candidates else ""
        regions = region_codes(self.text) or region_codes(pending_question)
        continued = self.state.lookup_matter == matter
        try:
            corpus_topic = self.corpus is not None and self.corpus.covers(matter)
        except OSError:
            self.unavailable = True
            corpus_topic = True
        region = regions[0] if len(regions) == 1 else ""
        if not regions:
            region = (self.state.lookup_region if continued else "") or self.state.preferred_region
        if matter in self.workflow.supported:
            benefit_period = re.search(r"(?:领(?:取)?|享受)[^，。？]{0,16}期间|医保|医疗保险|停领|停发", self.text)
            timing_or_fee = re.search(
                r"多久|几天|几个工作日|多长时间|多少钱|收费|费用|时限|进度|发放|到账|有效期", self.text,
            )
            reference_question = self.corpus is not None and (benefit_period or timing_or_fee or (
                self.reference_request and self.parsed.goal is None and not self.parsed.facts and not self.state.active))
            other_region = bool(region and region != REGION_CODE) or len(regions) > 1
            if not (other_region or reference_question):
                return False
            if not region and not regions:
                region = REGION_CODE
        elif not corpus_topic and not (region == REGION_CODE and self.corpus is not None and matter in TITLES):
            return False

        prior_query = self.state.lookup_text if continued and region == self.state.lookup_region else pending_question
        query = f"{prior_query[-600:]} {self.text}".strip()
        if self.rewrite and not (set(region_codes(self.rewrite)) - {region}):
            query = f"{self.rewrite} {self.text}"
        if region and not region_codes(query):
            query = f"{district_name(region)} {query}"
        self.state = Session(
            self.state.cases, lookup_matter=matter, lookup_region=region, lookup_text=query,
            preferred_region=self.state.preferred_region,
        )
        self.scope = "lookup" if region else "clarify_region"
        return True

    def required_check(self):
        if self.scope == "discovery":
            if self.graph_hits is None:
                return "graph_references"
            return "search_foshan" if self.hits is None else None
        if self.scope == "lookup" and self.state.lookup_region == REGION_CODE and self.graph_hits is None:
            return "graph_references"
        if self.scope == "lookup" and self.hits is None:
            return "search_foshan"
        if self.scope:
            return None
        if self.assessment is None:
            return "evaluate_case"
        if self.assessment.references and self.evidence is None:
            return "retrieve_evidence"
        if self.corpus is not None and self.hits is None:
            return "search_foshan"
        return None

    def compare(self, result):
        if self.scope in ("lookup", "discovery") or (self.case and self.corpus is not None):
            personal = bool(self.case and (self.case.goal != "method" or result["action"] != "answer"))
            return candidates(result, self.evidence or self.graph_hits or (), self.hits or (),
                              personal=personal, unavailable=self.unavailable)
        return None

    def result(self):
        if self.parsed is None:
            raise ProviderError("模型未调用问题理解工具。")
        if self.scope == "social":
            return turn_data(social_reply(self.state, self.parsed.dialogue_act))
        if self.scope == "capabilities":
            region = self.state.preferred_region
            topics = self.corpus.topics_for_region(region) if self.corpus else ()
            return turn_data(self.workflow.describe_capabilities(
                self.state, topics, region=region, catalog=self.catalog(region), summarize=self.parsed.dialogue_act == "coverage_followup",
            ))
        if self.scope == "matter_unclear":
            question = self.parsed.matter_question or (
                "请先确认您要咨询的办理事项。" if self.state.ambiguous_text else ASK_MATTER
            )
            return turn_data(Turn(self.state, "clarify_matter", question,
                             decision=Decision("matter_unclear", "当前存在事项歧义，需要先确认。")))
        if self.scope == "clarify_region":
            return turn_data(Turn(
                self.state, "clarify", "请问您要查询佛山哪个区的办理资料，还是市本级的资料？",
                decision=Decision("region_unclear", "按办理地区查找对应的佛山来源。"),
            ))
        if self.scope == "discovery":
            hits = (self.graph_hits or ()) + (self.hits or ())
            if not hits:
                reply = "检索库暂时不可用，请稍后重试。" if self.unavailable else "当前资料中没有找到相符依据，请补充具体需求或事项名称。"
                return turn_data(Turn(self.state, "partial", reply, decision=Decision(
                    "retrieval_unavailable" if self.unavailable else "missing_evidence", reply)))
            excerpts = "\n".join(f"[E{i}] {h.region} · {h.title} · {h.section}\n{h.text}"
                                 for i, h in enumerate(hits, 1))
            return turn_data(Turn(self.state, "answer", "以下是可能相关的资料，适用范围以各条来源为准。\n" + excerpts,
                                  hits, Decision("guide_reference", "按需求跨事项检索，尚未核定个人资格。")))
        if self.scope == "lookup":
            if self.hits is None:
                raise ProviderError("模型尚未检索当前事项和地区的佛山办理资料。")
            if not self.hits:
                return turn_data(Turn(
                    self.state, "partial", "暂未找到该地区与事项相符的可用资料，请核对当地官方办事指南。",
                    decision=Decision("missing_evidence", "当前版本的佛山资料缺少可引用来源。"),
                ))
            excerpts = "\n\n".join(
                f"[E{number}] {hit.region} · {hit.title}\n{hit.text}"
                for number, hit in enumerate(self.hits, 1)
            )
            return turn_data(Turn(
                self.state, "answer", "找到该地区的办事参考资料：\n\n" + excerpts, self.hits,
                Decision("guide_reference", "按地区和事项检索已收录的指南、材料或问答。"),
            ))
        if self.scope == "unsupported":
            return turn_data(Turn(Session(self.state.cases, preferred_region=self.state.preferred_region), "unsupported", "当前指南和规则尚未覆盖这个事项。",
                             decision=Decision("unsupported", "当前事项超出已接入范围。")))
        if self.assessment is None:
            raise ProviderError("模型尚未查询当前条件。")
        assessment = self.assessment
        refs = assessment.references
        if refs and self.evidence is None:
            raise ProviderError("模型尚未取回本轮判断所需的指南原文。")
        evidence = self.evidence or ()
        citations = {}
        for number, item in enumerate(evidence, 1):
            citations.setdefault(item.lines, f"[E{number}]")

        def with_sources(text, references):
            markers = " ".join(citations[ref] for ref in dict.fromkeys(references))
            return f"{text} {markers}"

        question = assessment.question
        missing = tuple(sorted(refs - citations.keys()))
        reply = [with_sources(statement.text, statement.references) for statement in assessment.statements
                 if statement.references and all(ref in citations for ref in statement.references)]
        unsupported = len(reply) < len(assessment.statements)
        supported_question = bool(
            question and question.references and all(ref in citations for ref in question.references)
        )
        unknown = bool(question and (self.parsed.cannot_confirm or self.case.clarification == "defer")
                       and self.case.pending == question.field)
        cases = dict(self.state.cases)
        cases[self.state.active] = pending_case(
            self.case, question.field if supported_question and not missing else None)
        self.state = replace(self.state, cases=cases)
        fields = (question.field,) if question else ()
        unresolved = assessment.unresolved
        if assessment.unresolved_references:
            unresolved = (with_sources(unresolved, assessment.unresolved_references)
                          if all(ref in citations for ref in assessment.unresolved_references) else "")
        if unresolved:
            reply.append(unresolved)
        if supported_question and not unknown and not missing and not unsupported:
            reply.append(with_sources(question.text, question.references))
            action, reason = "clarify", "missing_facts"
        elif missing or unsupported or (question and not supported_question):
            reply.append("部分判断或追问的原文依据仍需核对。")
            action, reason = "partial", "missing_evidence"
        elif assessment.unresolved or (not assessment.statements and not question):
            action, reason = "partial", "knowledge_gap"
        elif question:
            reply.append("这项信息仍需确认，您核实后可以补充。")
            action, reason = "partial", "user_unknown"
        else:
            action, reason = "answer", "ready"
        explanations = {"missing_facts": "仍有会影响本轮答复的关键事实，继续确认。",
                        "missing_evidence": "部分依据未取回，保留待核实状态。",
                        "knowledge_gap": "指南或规则对当前情况仍有未覆盖内容。",
                        "user_unknown": "用户暂时不清楚，停止重复追问并保留未知状态。",
                        "ready": "当前目标的规则结论与原文依据已齐备。"}
        return turn_data(Turn(self.state, action, "\n".join(reply) or "当前仍需补充有效依据。", evidence,
                         Decision(reason, explanations[reason], fields, missing, assessment.unresolved if unresolved else "")))


class ReactAgent:
    def __init__(self, workflow, provider, corpus=None, *, policy_store=None):
        self.policy_store = policy_store
        self.workflow, self.provider = workflow, provider
        self.corpus = corpus

    def local_turn(self, state, text):
        context = ToolContext(self.workflow, state, text, self.corpus)
        context.call("understand_question")
        if context.scope in ("lookup", "discovery") or (context.case and self.corpus is not None):
            while (check := context.required_check()):
                context.call(check)
            result = context.result()
            context.compare(result)
            return result
        if context.scope in {"social", "capabilities", "matter_unclear", "clarify_region"}:
            return context.result()
        return turn_data(self.workflow.handle_turn(state, text, corpus=self.corpus))

    def planning_titles(self, text, state, regions):
        if state.pending_condition:
            return list(state.needs)
        region = regions[0] if len(regions) == 1 else state.preferred_region
        try:
            titles = {**self.corpus.catalog(region), **TITLES}
            keys = list(self.corpus.suggest_topics(text, region)) if hasattr(self.corpus, "suggest_topics") else []
            keys.extend(h.matter for h in self.corpus.discover(text, region))
            return list(dict.fromkeys(titles[k][:80] for k in keys if k in titles))[:8]
        except OSError:
            return []

    def should_plan(self, state, text):
        parsed = self.workflow.interpret_current(text, state)
        if parsed.dialogue_act or stated_region(text):
            return False
        if state.pending_condition or open_question(text):
            return True
        if state.active or state.ambiguous_candidates or len(parsed.candidates) > 1:
            return False
        return (parsed.goal == "eligibility" or "符合条件" in text) and not set(parsed.candidates).intersection(
            self.workflow.supported)

    def run(self, state, text, config, emit=lambda event, data: None, *, history=(), presented=()):
        trace, usage = [], {}
        active = state.cases.get(state.active)
        region = stated_region(text)
        regions = region_codes(text)
        if len(regions) == 1 and (state.lookup_matter or re.search(r"我(?:现在)?(?:住)?在|改查|换成", text)):
            region = regions[0]
        if region and not (active and active.pending in {"last_insured_region", "birth_in_guangdong",
                                                         "planned_registration_in_guangdong"}):
            state = replace(state, preferred_region=region,
                            lookup_region=region if state.lookup_matter else state.lookup_region,
                            lookup_text="" if state.lookup_matter and state.lookup_region
                            and region != state.lookup_region else state.lookup_text)
        messages = prompt(state, text, history, presented)
        result = None
        route = "conversation"
        rendering = "model"
        retried = False
        selection = None

        def execute(name, args=None):
            item = {"step": len(trace) + 1, "tool": name if name in TOOL_LABELS else "unknown",
                    "label": TOOL_LABELS.get(name, "未注册工具"), "placeholder": False,
                    "status": "running", "arguments": args or {}, "requested": route}
            emit("tool_start", dict(item))
            started = time.monotonic()
            observation = context.call(name, args)
            item.update(status="error" if "error" in observation else "completed",
                        latency_ms=round((time.monotonic() - started) * 1000), observation=observation)
            trace.append(item)
            emit("tool_end", dict(item))
            return observation

        try:
            for step in range(1, config["max_steps"] + 1):
                emit("model_start", {"step": step, "model": config["model"],
                                     "label": "正在对照图谱与检索原文" if selection else
                                     "正在组织答复" if result else "正在理解您的问题"})
                structured = hasattr(self.provider, "completion") and hasattr(self.corpus, "discover")
                if selection and structured:
                    draft, step_usage = self.provider.completion(config, selection.messages(text, history, retried))
                    message = {"content": draft}
                elif step == 1 and structured and self.should_plan(state, text):
                    examples = self.planning_titles(text, state, regions)
                    message, step_usage = discovery_plan(self.provider, config, state, text, history, examples)
                else:
                    message, step_usage = self.provider.step(config, messages, TOOLS)
                for key, value in step_usage.items():
                    usage[key] = usage.get(key, 0) + value
                calls = message.get("tool_calls") or []
                draft = (message.get("content") or "").strip()
                if selection:
                    if not calls and selection.apply(draft):
                        rendering = "selected"
                        if structured and self.policy_store is not None:
                            process_eligibility(self.policy_store, result, text, self.provider, config, usage)
                        break
                    if not retried and step < config["max_steps"]:
                        retried = True
                        messages.append({"role": "user", "content": (
                            "请按上一条工具的要求重新选择，只返回合法JSON。编号必须来自候选，个人核验必须保留全部K编号且answer为空。")})
                        continue
                    rendering = "verified"
                    break
                if not calls:
                    if result is not None:
                        if render(result, draft):
                            break
                        if result["decision"]["reason"] == "guide_reference" and step < config["max_steps"] and not retried:
                            retried = True
                            messages.append({"role": "user", "content": (
                                "请重新作答。只概括本轮资料中一条最相关的内容，注明有效来源编号如 [E1]。"
                                "不判断个人资格，不添加数字、链接或未被问及的内容。")})
                            continue
                        rendering = "verified"
                        break
                    explicit = detect_matters(text)[0]
                    parsed = self.workflow.interpret_current(text, state)
                    if len(parsed.candidates) > 1:
                        # The model may ask a clarification directly. Save the
                        # alternatives so a short answer can resolve it.
                        result = self.local_turn(state, text)
                        rendering = "verified"
                        break
                    if (active and job_loss_followup(active, parsed, text)
                            and re.search(r"正常结束|正常离职|到期|期满|不清楚|不知道", text)):
                        result = self.local_turn(state, text)
                        rendering = "verified"
                        break
                    if explicit or parsed.facts or parsed.goal or (region and state.lookup_matter):
                        raise ProviderError("业务咨询需要核验本轮资料。")
                    if not conversational(draft, active):
                        if not retried and step < config["max_steps"]:
                            retried = True
                            messages.append({"role": "user", "content": (
                                "请只回应我最后一句话。如果是在聊天、询问身份或回顾对话，用一句话回答，"
                                "不要附带业务条件或上次的追问。具体办事请调用对应工具。")})
                            continue
                        raise ProviderError("未取得可验证的答复。")
                    reason = {"identity": "identity", "greeting": "social", "thanks": "social"}.get(
                        parsed.dialogue_act, "conversation")
                    result = turn_data(Turn(state, "answer", draft, decision=Decision(reason, "根据本次对话回应。")))
                    break
                if result and result["decision"]["reason"] != "capabilities":
                    rendering = "verified"
                    break
                route, args, safe_call = plan_calls(calls)
                messages.append({"role": "assistant", "content": None, "tool_calls": [safe_call]})
                context = ToolContext(self.workflow, state, text, self.corpus)
                if route not in SCHEMAS:
                    observation = execute("unknown")
                else:
                    if route == "list_services" and not (state.pending_condition and stated_region(text)):
                        if len(regions) == 1:
                            context.state = replace(state, preferred_region=regions[0])
                        listing = execute("list_services")
                        result = context.result()
                        result["catalog"] = listing
                    else:
                        context.open_request = route == "discover_services" or bool(state.pending_condition and stated_region(text))
                        context.reference_request = route == "search_foshan"
                        execute("understand_question", args)
                        # The model selects the request. Mandatory checks run
                        # atomically so it cannot opt out of graph evidence.
                        while (check := context.required_check()):
                            execute(check)
                        result = context.result()
                        selection = context.compare(result)
                        if selection:
                            messages.append({"role": "tool", "tool_call_id": safe_call["id"],
                                             "content": json.dumps(selection.prompt(), ensure_ascii=False)})
                            continue
                        if result.get("comparison", {}).get("choice") == "kg" and not context.case:
                            rendering = "verified"
                            break
                    if (result.get("case") or {}).get("clarification"):
                        # No model preamble claiming an unconfirmed fact was recorded.
                        rendering = "verified"
                        break
                    if result["decision"]["reason"] not in {
                            "capabilities", "guide_reference", "ready", "missing_facts"}:
                        rendering = "verified"
                        break
                    if result["decision"]["reason"] == "capabilities" and "catalog" not in result:
                        result["catalog"] = execute("list_services")
                    observation = composition(result)
                messages.append({"role": "tool", "tool_call_id": safe_call["id"],
                                 "content": json.dumps(observation, ensure_ascii=False)})
            else:
                raise ProviderError("本轮模型步骤达到上限。")
            result["generation"] = {"mode": "react", "model": config["model"], "usage": usage,
                                    "steps": step, "tool_calls": len(trace), "route": route, "rendering": rendering}
        except ProviderError as exc:
            if result is None:
                result = self.local_turn(state, text)
            result["generation"] = {"mode": "fallback", "model": config.get("model", ""),
                                    "reason": "react_incomplete", "error": str(exc), "usage": usage}
            emit("fallback", {"label": "使用本地流程完成本轮", "reason": "react_incomplete", "error": str(exc)})
        if "catalog" in result:
            catalog = result.pop("catalog")
            if "presented" not in result:
                result["presented"] = [key for key, title in catalog["topics"].items() if title in result["reply"]]
        result["trace"] = trace
        return result
