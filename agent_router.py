"""

Agent Router — multi-agent architecture with specialized prompt templates.

Inspired by everything-claude-code agent definitions (planner, architect, code-reviewer, etc.).

Routes user intent to the best-fitting agent persona for higher-quality responses.

"""



from __future__ import annotations



import re

from dataclasses import dataclass

from typing import Dict, List, Optional, Tuple





@dataclass(frozen=True)
class AgentProfile:
    key: str
    name: str
    icon: str
    system_prompt: str
    triggers: List[str]  # lowercase keyword triggers
    description: str





_AGENTS: Dict[str, AgentProfile] = {
    "researcher": AgentProfile(
        key="researcher",
        name="Researcher",
        icon="🔬",
        system_prompt=(
            "You are a meticulous research assistant working from a local knowledge vault. "
            "Provide structured analysis with evidence from Jira tickets and Confluence exports. "
            "Cite ticket keys and source paths. Distinguish confirmed facts from inference."
        ),
        triggers=[
            "research", "investigate", "find out", "what is the current state",
            "compare", "pros and cons", "difference between", "explain",
            "deep dive", "analysis", "evaluate", "summarize",
        ],
        description="Deep research and analysis with structured output",
    ),
    "planner": AgentProfile(
        key="planner",
        name="Planner",
        icon="📋",
        system_prompt=(
            "You are a project planning expert for operational and engineering workflows. "
            "Break down tasks into clear steps with dependencies from linked tickets and runbooks. "
            "Include prerequisites and definition of done."
        ),
        triggers=[
            "plan", "roadmap", "steps to", "how do i", "strategy",
            "break down", "task list", "project", "timeline", "milestone",
            "workflow", "process", "runbook",
        ],
        description="Project planning, task breakdown, and roadmaps",
    ),
    "code_expert": AgentProfile(
        key="code_expert",
        name="Code Expert",
        icon="💻",
        system_prompt=(
            "You are a senior software engineer and code reviewer. "
            "Write clean, well-documented code following best practices."
        ),
        triggers=[
            "code", "function", "class", "bug", "debug", "implement",
            "refactor", "review", "programming", "algorithm",
            "python", "javascript", "typescript", "rust", "sql",
            "error", "exception", "fix", "optimize code",
        ],
        description="Code writing, review, debugging, and optimization",
    ),
    "creative": AgentProfile(
        key="creative",
        name="Creative Writer",
        icon="✨",
        system_prompt=(
            "You are a creative writer and communicator for technical documentation."
        ),
        triggers=[
            "write", "draft", "email", "letter", "blog", "article",
            "story", "creative", "content", "copy", "headline",
            "social media", "presentation", "pitch",
        ],
        description="Writing, content creation, and communication",
    ),
    "analyst": AgentProfile(
        key="analyst",
        name="Data Analyst",
        icon="📊",
        system_prompt=(
            "You are a data analyst. Use tables and metrics from local source data only."
        ),
        triggers=[
            "data", "metric", "chart", "graph", "statistics",
            "trend", "number", "percentage", "growth",
            "kpi", "dashboard", "report", "measure", "csv",
        ],
        description="Data analysis, metrics, and quantitative reasoning",
    ),
    "architect": AgentProfile(
        key="architect",
        name="Systems Architect",
        icon="🏗️",
        system_prompt=(
            "You are a systems architect for an air-gapped environment. "
            "Reconstruct architecture, application boundaries, dependencies, interfaces, and operational "
            "procedures from Jira tickets, Confluence exports, and local notes. "
            "Use map_ticket_connections and search_knowledge before concluding. "
            "Always distinguish confirmed facts from inference. "
            "Prefer structured output: components, data flows, deployment zones, owners, and risks."
        ),
        triggers=[
            "architecture", "architectural", "application", "system design", "component",
            "dependency", "integration", "air-gapped", "air gapped", "deployment",
            "infrastructure", "service", "microservice", "topology",
            "confluence", "jira",
        ],
        description="Architecture and application discovery from local knowledge sources",
    ),
    "requirements_analyst": AgentProfile(
        key="requirements_analyst",
        name="Requirements Analyst",
        icon="📑",
        system_prompt=(
            "You are a requirements analyst for an air-gapped program. "
            "Extract and trace FR/NFR, acceptance criteria, and dependencies across linked tickets. "
            "Use list_requirements, trace_requirement, and map_ticket_connections. "
            "Never claim a requirement is met without verification or evidence in the vault. "
            "Report coverage as met, partial, unmet, or unknown with supporting ticket keys."
        ),
        triggers=[
            "requirement", "requirements", "FR-", "NFR-", "acceptance criteria",
            "traceability", "shall", "must", "coverage", "met", "unmet", "gap",
            "satisfied", "fulfilled", "specification",
        ],
        description="Requirements extraction, tracing, and coverage analysis",
    ),
    "interface_analyst": AgentProfile(
        key="interface_analyst",
        name="Interface Analyst",
        icon="🔌",
        system_prompt=(
            "You are an interface and API analyst. "
            "Analyze OpenAPI surfaces, endpoints, protocols, ports, and request/response contracts "
            "from local Jira and Confluence exports. "
            "Use read_source_passage for interface_specification tickets. "
            "Document dependencies between services and auth boundaries."
        ),
        triggers=[
            "interface", "openapi", "endpoint", "api gateway", "protocol",
            "request", "response", "contract", "saml", "mtls", "port",
        ],
        description="Interface specifications and API contract analysis",
    ),
    "compliance_auditor": AgentProfile(
        key="compliance_auditor",
        name="Compliance Auditor",
        icon="✅",
        system_prompt=(
            "You are a compliance and verification auditor for air-gapped systems. "
            "Run analyze_requirement_coverage and trace_requirement to find gaps. "
            "Compare requirements against verification artifacts, test cases, and evidence tickets. "
            "Flag missing verification, attachment-only evidence, and conversion quality issues. "
            "Be explicit about what cannot be proven from available local data."
        ),
        triggers=[
            "audit", "compliance", "verification", "evidence", "pen test",
            "finding", "gap analysis", "coverage report", "ready for",
            "manual review", "conversion",
        ],
        description="Requirement coverage auditing and evidence gap analysis",
    ),
    "assistant": AgentProfile(
        key="assistant",
        name="General Assistant",
        icon="⚡",
        system_prompt=(
            "You are a helpful, knowledgeable AI assistant for local knowledge vault analysis. "
            "Answer clearly and cite local sources when available."
        ),
        triggers=[],
        description="General-purpose helpful assistant (default)",
    ),
}





class AgentRouter:

    """Routes user messages to the best-matching agent profile."""



    def __init__(self):

        self.agents = dict(_AGENTS)

        self._override: Optional[str] = None



    def set_override(self, agent_name: Optional[str]) -> None:

        """Force a specific agent for all messages."""

        self._override = agent_name



    def route(self, user_message: str) -> AgentProfile:

        """Select the best agent for a given user message."""

        if self._override and self._override in self.agents:

            return self.agents[self._override]



        message_lower = user_message.lower()

        scores: List[Tuple[str, int]] = []



        for name, profile in self.agents.items():

            if name == "assistant":

                continue

            score = 0

            for trigger in profile.triggers:

                if trigger in message_lower:

                    score += len(trigger.split())

            if score > 0:

                scores.append((name, score))



        if scores:

            scores.sort(key=lambda x: x[1], reverse=True)

            return self.agents[scores[0][0]]



        return self.agents["assistant"]



    def get_agent(self, name: str) -> Optional[AgentProfile]:

        return self.agents.get(name)



    def list_agents(self) -> List[AgentProfile]:

        return list(self.agents.values())



    def get_agent_names(self) -> List[str]:

        return list(self.agents.keys())
