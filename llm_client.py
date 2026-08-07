"""

Air-gapped Ollama chat client for mo_bot.



Features:



- Blocking chat responses

- Streaming chat responses

- Native Ollama tool-call normalization

- Tool-name validation against ToolRegistry

- Structured response diagnostics

- One retry when Ollama produces reasoning without final content

- JSON generation for knowledge extraction workflows

- Grounded-answer generation from local source context



This module does not provide or invoke internet-search capabilities.

"""



from __future__ import annotations



import json

import logging

import re

from typing import Any, Dict, Generator, List, Optional, Set



import requests





log = logging.getLogger(__name__)





class OllamaChatClient:

    """

    Local Ollama API client.



    The client supports ordinary chat, structured JSON generation,

    grounded document answers, streaming output, and native tool calls.

    """



    def __init__(

        self,

        base_url: str = "http://127.0.0.1:11434",

        model: str = "gpt-oss:20b",

        timeout: int = 600,

        default_temperature: float = 0.2,

        default_top_p: float = 0.9,

        default_max_tokens: int = 4000,

        default_think: str | bool = False,

    ) -> None:

        self.base_url = base_url.rstrip("/")

        self.model = model

        self.timeout = timeout

        self.default_temperature = default_temperature

        self.default_top_p = default_top_p

        self.default_max_tokens = default_max_tokens

        self.default_think = default_think



    # ------------------------------------------------------------------

    # Public chat methods

    # ------------------------------------------------------------------



    def chat(

        self,

        messages: List[Dict[str, Any]],

        model: Optional[str] = None,

        temperature: Optional[float] = None,

        top_p: Optional[float] = None,

        max_tokens: Optional[int] = None,

        think: Optional[str | bool] = None,

        tools: Optional[List[Dict[str, Any]]] = None,

        retry_empty: bool = True,

    ) -> str:

        """

        Return one complete response as a string.



        Compatibility behavior:



        - final model content is returned directly;

        - tool calls are returned as ```tool_call blocks;

        - errors are returned as strings beginning with "Error:".

        """



        result = self.chat_result(

            messages=messages,

            model=model,

            temperature=temperature,

            top_p=top_p,

            max_tokens=max_tokens,

            think=think,

            tools=tools,

            retry_empty=retry_empty,

        )



        status = result.get("status")



        if status == "success":

            return str(

                result.get("content") or ""

            )



        if status == "tool_call":

            calls = result.get(

                "normalized_tool_calls",

                [],

            )



            return "\n".join(

                str(call)

                for call in calls

                if call

            )



        return (

            "Error: "

            + str(

                result.get(

                    "error",

                    "Unknown Ollama error.",

                )

            )

        )



    def chat_result(

        self,

        messages: List[Dict[str, Any]],

        model: Optional[str] = None,

        temperature: Optional[float] = None,

        top_p: Optional[float] = None,

        max_tokens: Optional[int] = None,

        think: Optional[str | bool] = None,

        tools: Optional[List[Dict[str, Any]]] = None,

        retry_empty: bool = True,

    ) -> Dict[str, Any]:

        """

        Return a structured non-streaming Ollama result.



        Result statuses:



        - success

        - tool_call

        - error

        """



        model_to_use = model or self.model



        payload = self._build_payload(

            messages=messages,

            model=model_to_use,

            stream=False,

            temperature=temperature,

            top_p=top_p,

            max_tokens=max_tokens,

            think=think,

            tools=tools,

        )



        first_result = self._post_chat(

            payload

        )



        if (

            first_result.get("status")

            in {"success", "tool_call"}

        ):

            return first_result



        if (

            retry_empty

            and first_result.get(

                "error_type"

            )

            in {

                "reasoning_without_content",

                "empty_response",

            }

        ):

            retry_messages = list(messages)



            retry_messages.append({

                "role": "system",

                "content": (

                    "Return the final answer now. "

                    "Do not continue hidden reasoning. "

                    "Do not omit the final response. "

                    "When a tool is required, return one valid "

                    "tool call using an available tool."

                ),

            })



            retry_payload = self._build_payload(

                messages=retry_messages,

                model=model_to_use,

                stream=False,

                temperature=(

                    0.1

                    if temperature is None

                    else min(

                        float(temperature),

                        0.2,

                    )

                ),

                top_p=(

                    0.8

                    if top_p is None

                    else min(

                        float(top_p),

                        0.9,

                    )

                ),

                max_tokens=(

                    max_tokens

                    or self.default_max_tokens

                ),

                think="low",

                tools=tools,

            )



            retry_result = self._post_chat(

                retry_payload

            )



            retry_result[

                "retry_attempted"

            ] = True



            retry_result[

                "first_attempt"

            ] = {

                "error": first_result.get(

                    "error"

                ),

                "error_type": (

                    first_result.get(

                        "error_type"

                    )

                ),

                "thinking_characters": (

                    first_result.get(

                        "thinking_characters",

                        0,

                    )

                ),

                "done_reason": (

                    first_result.get(

                        "done_reason"

                    )

                ),

            }



            return retry_result



        first_result[

            "retry_attempted"

        ] = False



        return first_result



    def chat_stream(

        self,

        messages: List[Dict[str, Any]],

        model: Optional[str] = None,

        temperature: float = 0.2,

        top_p: float = 0.9,

        max_tokens: int = 4000,

        think: str | bool = "low",

        tools: Optional[List[Dict[str, Any]]] = None,

        retry_empty: bool = True,

    ) -> Generator[str, None, None]:

        """

        Stream Ollama output.



        Native tool calls are converted into the textual

        ```tool_call format expected by the existing application.



        If streaming produces only reasoning and no final content,

        one non-streaming retry is performed.

        """



        model_to_use = model or self.model



        payload = self._build_payload(

            messages=messages,

            model=model_to_use,

            stream=True,

            temperature=temperature,

            top_p=top_p,

            max_tokens=max_tokens,

            think=think,

            tools=tools,

        )



        received_output = False

        thinking_characters = 0

        done_reason: Optional[str] = None

        stream_failed = False



        try:

            with requests.post(

                f"{self.base_url}/api/chat",

                json=payload,

                timeout=self.timeout,

                stream=True,

            ) as response:

                response.raise_for_status()



                for raw_line in response.iter_lines():

                    if not raw_line:

                        continue



                    try:

                        if isinstance(

                            raw_line,

                            bytes,

                        ):

                            raw_line = raw_line.decode(

                                "utf-8"

                            )



                        chunk = json.loads(

                            raw_line

                        )



                    except (

                        UnicodeDecodeError,

                        json.JSONDecodeError,

                    ):

                        log.warning(

                            "Skipping invalid Ollama "

                            "stream line: %r",

                            raw_line,

                        )

                        continue



                    if chunk.get("error"):

                        raise RuntimeError(

                            str(

                                chunk["error"]

                            )

                        )



                    message = chunk.get(

                        "message",

                        {},

                    )



                    if not isinstance(

                        message,

                        dict,

                    ):

                        message = {}



                    thinking = str(

                        message.get(

                            "thinking"

                        )

                        or ""

                    )



                    content = str(

                        message.get(

                            "content"

                        )

                        or ""

                    )



                    tool_calls = message.get(

                        "tool_calls",

                        [],

                    )



                    if thinking:

                        thinking_characters += len(

                            thinking

                        )



                    if isinstance(

                        tool_calls,

                        list,

                    ):

                        for tool_call in tool_calls:

                            normalized = (

                                self._normalize_tool_call(

                                    tool_call

                                )

                            )



                            if normalized:

                                received_output = True

                                yield normalized



                    if content:

                        received_output = True

                        yield content



                    if chunk.get("done"):

                        done_reason = chunk.get(

                            "done_reason"

                        )



                        log.info(

                            "Ollama stream complete: "

                            "done_reason=%r, "

                            "thinking_chars=%d, "

                            "received_output=%s",

                            done_reason,

                            thinking_characters,

                            received_output,

                        )



                        break



        except requests.RequestException as exc:

            stream_failed = True



            yield (

                "\n\n_Error: Ollama request failed: "

                f"{type(exc).__name__}: {exc}_"

            )



        except Exception as exc:

            stream_failed = True



            log.exception(

                "Ollama streaming request failed"

            )



            yield (

                "\n\n_Error: "

                f"{type(exc).__name__}: {exc}_"

            )



        if (

            stream_failed

            or received_output

        ):

            return



        if retry_empty:

            retry_result = self.chat_result(

                messages=messages,

                model=model_to_use,

                temperature=min(

                    temperature,

                    0.2,

                ),

                top_p=min(

                    top_p,

                    0.9,

                ),

                max_tokens=max_tokens,

                think="low",

                tools=tools,

                retry_empty=False,

            )



            if (

                retry_result.get("status")

                == "success"

            ):

                yield str(

                    retry_result.get(

                        "content",

                        "",

                    )

                )

                return



            if (

                retry_result.get("status")

                == "tool_call"

            ):

                for call in retry_result.get(

                    "normalized_tool_calls",

                    [],

                ):

                    if call:

                        yield str(call)



                return



            yield (

                "\n\n_Error: Ollama returned neither "

                "final content nor a tool call after "

                "one retry. "

                f"Reasoning characters: "

                f"{thinking_characters}; "

                f"completion reason: "

                f"{done_reason or 'unknown'}; "

                f"retry error: "

                f"{retry_result.get('error', 'unknown')}._"

            )



            return



        yield (

            "\n\n_Error: Ollama returned neither "

            "final content nor a tool call. "

            f"Reasoning characters: "

            f"{thinking_characters}; "

            f"completion reason: "

            f"{done_reason or 'unknown'}._"

        )



    # ------------------------------------------------------------------

    # Structured generation

    # ------------------------------------------------------------------



    def generate_json(

        self,

        messages: List[Dict[str, Any]],

        model: Optional[str] = None,

        temperature: float = 0.1,

        top_p: float = 0.8,

        max_tokens: int = 4000,

        think: str | bool = "low",

        schema_description: Optional[str] = None,

        retry_empty: bool = True,

    ) -> Dict[str, Any]:

        """

        Generate and parse a JSON object from Ollama.



        The response includes both the parsed JSON and generation

        diagnostics. This method does not execute tools.

        """



        json_messages = list(messages)



        system_instruction = (

            "Return exactly one valid JSON object. "

            "Do not wrap it in Markdown fences. "

            "Do not include commentary before or after the JSON. "

            "Use only information provided in the request."

        )



        if schema_description:

            system_instruction += (

                "\nRequired structure:\n"

                + schema_description.strip()

            )



        json_messages.insert(

            0,

            {

                "role": "system",

                "content": (

                    system_instruction

                ),

            },

        )



        payload = self._build_payload(

            messages=json_messages,

            model=model or self.model,

            stream=False,

            temperature=temperature,

            top_p=top_p,

            max_tokens=max_tokens,

            think=think,

            tools=None,

            response_format="json",

        )



        result = self._post_chat(

            payload

        )



        if (

            result.get("status")

            == "error"

            and retry_empty

            and result.get("error_type")

            in {

                "reasoning_without_content",

                "empty_response",

            }

        ):

            payload["think"] = "low"



            payload["messages"].append({

                "role": "system",

                "content": (

                    "Return the complete JSON object now."

                ),

            })



            result = self._post_chat(

                payload

            )



            result[

                "retry_attempted"

            ] = True



        if result.get("status") != "success":

            return result



        content = str(

            result.get("content")

            or ""

        ).strip()



        parsed = self._parse_json_content(

            content

        )



        if parsed["status"] != "success":

            return {

                "status": "error",

                "error_type": (

                    "invalid_json"

                ),

                "error": parsed["error"],

                "raw_content": content,

                "thinking_characters": (

                    result.get(

                        "thinking_characters",

                        0,

                    )

                ),

                "done_reason": (

                    result.get(

                        "done_reason"

                    )

                ),

            }



        return {

            "status": "success",

            "data": parsed["data"],

            "raw_content": content,

            "model": result.get(

                "model"

            ),

            "thinking_characters": (

                result.get(

                    "thinking_characters",

                    0,

                )

            ),

            "done_reason": result.get(

                "done_reason"

            ),

            "prompt_eval_count": (

                result.get(

                    "prompt_eval_count"

                )

            ),

            "eval_count": result.get(

                "eval_count"

            ),

        }



    def generate_grounded_answer(

        self,

        question: str,

        source_context: str,

        model: Optional[str] = None,

        task_instruction: Optional[str] = None,

        max_tokens: int = 3000,

        temperature: float = 0.1,

        top_p: float = 0.8,

    ) -> Dict[str, Any]:

        """

        Generate an answer grounded only in supplied local sources.

        """



        instruction = (

            task_instruction

            or (

                "Answer the request directly using only "

                "the supplied local source passages."

            )

        )



        messages = [

            {

                "role": "system",

                "content": (

                    "You are a fully air-gapped local "

                    "document-analysis assistant.\n"

                    "Internet access is unavailable.\n"

                    "Use only the supplied local sources.\n"

                    "Do not invent facts, dates, requirements, "

                    "capabilities, relationships, or conclusions.\n"

                    "Cite findings using the source labels provided "

                    "in the context, such as [SOURCE 1].\n"

                    "State clearly when the sources are insufficient.\n"

                    "Return only the final answer."

                ),

            },

            {

                "role": "user",

                "content": (

                    f"TASK:\n{instruction.strip()}\n\n"

                    f"QUESTION:\n{question.strip()}\n\n"

                    f"LOCAL SOURCES:\n{source_context.strip()}"

                ),

            },

        ]



        return self.chat_result(

            messages=messages,

            model=model,

            temperature=temperature,

            top_p=top_p,

            max_tokens=max_tokens,

            think="low",

            tools=None,

            retry_empty=True,

        )



    # ------------------------------------------------------------------

    # Ollama request handling

    # ------------------------------------------------------------------



    def _build_payload(

        self,

        messages: List[Dict[str, Any]],

        model: str,

        stream: bool,

        temperature: Optional[float],

        top_p: Optional[float],

        max_tokens: Optional[int],

        think: Optional[str | bool],

        tools: Optional[List[Dict[str, Any]]],

        response_format: Optional[str] = None,

    ) -> Dict[str, Any]:

        payload: Dict[str, Any] = {

            "model": model,

            "messages": messages,

            "stream": stream,

            "think": (

                self.default_think

                if think is None

                else think

            ),

            "options": {

                "temperature": (

                    self.default_temperature

                    if temperature is None

                    else float(temperature)

                ),

                "top_p": (

                    self.default_top_p

                    if top_p is None

                    else float(top_p)

                ),

                "num_predict": (

                    self.default_max_tokens

                    if max_tokens is None

                    else int(max_tokens)

                ),

            },

            "keep_alive": "10m",

        }



        if tools:

            payload["tools"] = tools



        if response_format:

            payload["format"] = (

                response_format

            )



        return payload



    def _post_chat(

        self,

        payload: Dict[str, Any],

    ) -> Dict[str, Any]:

        try:

            response = requests.post(

                f"{self.base_url}/api/chat",

                json=payload,

                timeout=self.timeout,

            )



            response.raise_for_status()



        except requests.RequestException as exc:

            return {

                "status": "error",

                "error_type": (

                    "request_failure"

                ),

                "error": (

                    "Ollama request failed: "

                    f"{type(exc).__name__}: {exc}"

                ),

            }



        try:

            data = response.json()



        except ValueError as exc:

            return {

                "status": "error",

                "error_type": (

                    "invalid_response_json"

                ),

                "error": (

                    "Ollama returned invalid JSON: "

                    f"{type(exc).__name__}: {exc}"

                ),

                "raw_response": (

                    response.text[:4000]

                ),

            }



        if not isinstance(data, dict):

            return {

                "status": "error",

                "error_type": (

                    "invalid_response_shape"

                ),

                "error": (

                    "Ollama response was not a JSON object."

                ),

            }



        if data.get("error"):

            return {

                "status": "error",

                "error_type": (

                    "ollama_error"

                ),

                "error": str(

                    data["error"]

                ),

                "ollama_response": data,

            }



        message = data.get(

            "message",

            {},

        )



        if not isinstance(

            message,

            dict,

        ):

            return {

                "status": "error",

                "error_type": (

                    "missing_message"

                ),

                "error": (

                    "Ollama response did not contain "

                    "a valid message object."

                ),

                "ollama_response": data,

            }



        content = str(

            message.get("content")

            or ""

        ).strip()



        thinking = str(

            message.get("thinking")

            or ""

        )



        tool_calls = message.get(

            "tool_calls",

            [],

        )



        diagnostics = {

            "model": data.get(

                "model"

            ),

            "created_at": data.get(

                "created_at"

            ),

            "done": data.get(

                "done"

            ),

            "done_reason": data.get(

                "done_reason"

            ),

            "thinking_characters": len(

                thinking

            ),

            "prompt_eval_count": (

                data.get(

                    "prompt_eval_count"

                )

            ),

            "eval_count": data.get(

                "eval_count"

            ),

            "total_duration": data.get(

                "total_duration"

            ),

            "load_duration": data.get(

                "load_duration"

            ),

            "prompt_eval_duration": (

                data.get(

                    "prompt_eval_duration"

                )

            ),

            "eval_duration": data.get(

                "eval_duration"

            ),

        }



        if isinstance(

            tool_calls,

            list,

        ) and tool_calls:

            normalized_calls: List[str] = []



            rejected_calls: List[

                Dict[str, Any]

            ] = []



            for tool_call in tool_calls:

                normalized = (

                    self._normalize_tool_call(

                        tool_call

                    )

                )



                if normalized:

                    normalized_calls.append(

                        normalized

                    )

                else:

                    rejected_calls.append(

                        tool_call

                        if isinstance(

                            tool_call,

                            dict,

                        )

                        else {

                            "raw": str(

                                tool_call

                            )

                        }

                    )



            if normalized_calls:

                return {

                    "status": "tool_call",

                    "tool_calls": tool_calls,

                    "normalized_tool_calls": (

                        normalized_calls

                    ),

                    "rejected_tool_calls": (

                        rejected_calls

                    ),

                    **diagnostics,

                }



        if content:

            return {

                "status": "success",

                "content": content,

                **diagnostics,

            }



        if thinking:

            return {

                "status": "error",

                "error_type": (

                    "reasoning_without_content"

                ),

                "error": (

                    "Ollama returned reasoning but no "

                    "final content or valid tool call."

                ),

                **diagnostics,

            }



        return {

            "status": "error",

            "error_type": (

                "empty_response"

            ),

            "error": (

                "Ollama returned an empty response."

            ),

            **diagnostics,

        }



    # ------------------------------------------------------------------

    # Tool-call normalization

    # ------------------------------------------------------------------



    @classmethod

    def _normalize_tool_call(

        cls,

        tool_call: Dict[str, Any],

    ) -> str:

        """

        Normalize a native Ollama tool call into:



        ```tool_call

        {"tool": "...", "arguments": {...}}

        ```



        Invalid, unavailable, or internet-related tool calls are rejected.

        """



        if not isinstance(

            tool_call,

            dict,

        ):

            return ""



        function_data = tool_call.get(

            "function",

            {},

        )



        if not isinstance(

            function_data,

            dict,

        ):

            return ""



        tool_name = function_data.get(

            "name"

        )



        tool_arguments = (

            function_data.get(

                "arguments",

                {},

            )

        )



        tool_arguments = (

            cls._parse_tool_arguments(

                tool_arguments

            )

        )



        if tool_name == "tool_call":

            nested_name = (

                tool_arguments.get(

                    "tool"

                )

            )



            nested_arguments = (

                tool_arguments.get(

                    "arguments",

                    {},

                )

            )



            if isinstance(

                nested_name,

                str,

            ):

                tool_name = nested_name



            tool_arguments = (

                cls._parse_tool_arguments(

                    nested_arguments

                )

            )



        if (

            not isinstance(

                tool_name,

                str,

            )

            or not tool_name.strip()

        ):

            return ""



        tool_name = tool_name.strip()



        namespace_prefixes = (

            "repo_browser.",

            "filesystem.",

            "file_system.",

            "knowledge.",

            "knowledge_graph.",

            "memory.",

            "tools.",

            "tool.",

        )



        for prefix in namespace_prefixes:

            if tool_name.startswith(

                prefix

            ):

                tool_name = tool_name[

                    len(prefix):

                ]

                break



        aliases = {

            "print_tree": (

                "list_directory"

            ),

            "directory_tree": (

                "list_directory"

            ),

            "tree": "list_directory",

            "ls": "list_directory",

            "list_dir": (

                "list_directory"

            ),

            "list_files": (

                "list_directory"

            ),

            "read_file_contents": (

                "read_file"

            ),

            "cat": "read_file",

            "find": "find_files",

            "search_files": (

                "find_files"

            ),

            "grep": (

                "search_file_contents"

            ),

            "search_vault": (

                "search_knowledge"

            ),

            "knowledge_search": (

                "search_knowledge"

            ),

            "graph_search": (

                "search_knowledge"

            ),

            "get_node": (

                "get_knowledge_node"

            ),

            "lookup_node": (

                "get_knowledge_node"

            ),

            "get_relationships": (

                "get_node_relationships"

            ),

            "related_sources": (

                "find_related_sources"

            ),

            "read_source": (

                "read_source_passage"

            ),

            "review_queue": (

                "get_review_queue"

            ),

            "remember_preference_value": (

                "remember_preference"

            ),

            "recall_preference": (

                "recall_preferences"

            ),

            "propose_knowledge": (

                "submit_knowledge_candidate"

            ),

            "submit_memory_candidate": (

                "submit_knowledge_candidate"

            ),

        }



        tool_name = aliases.get(

            tool_name,

            tool_name,

        )



        forbidden_tools = {

            "web_search",

            "internet_search",

            "search_web",

            "browse_web",

            "browser",

            "duckduckgo",

            "google_search",

            "bing_search",

            "remember",

            "recall",

        }



        if tool_name in forbidden_tools:

            log.warning(

                "Rejected unavailable or unsafe "

                "tool call: %s",

                tool_name,

            )

            return ""



        available_tools = (

            cls._available_tool_names()

        )



        if (

            available_tools

            and tool_name

            not in available_tools

        ):

            log.warning(

                "Rejected unknown tool call %r. "

                "Available tools: %s",

                tool_name,

                sorted(

                    available_tools

                ),

            )

            return ""



        normalized = {

            "tool": tool_name,

            "arguments": tool_arguments,

        }



        log.info(

            "Normalized tool call: %s",

            json.dumps(

                normalized,

                indent=2,

                ensure_ascii=False,

                default=str,

            ),

        )



        return (

            "```tool_call\n"

            + json.dumps(

                normalized,

                ensure_ascii=False,

                default=str,

            )

            + "\n```"

        )



    @staticmethod

    def _parse_tool_arguments(

        value: Any,

    ) -> Dict[str, Any]:

        if isinstance(

            value,

            dict,

        ):

            return value



        if isinstance(

            value,

            str,

        ):

            stripped = value.strip()



            if not stripped:

                return {}



            try:

                parsed = json.loads(

                    stripped

                )



                if isinstance(

                    parsed,

                    dict,

                ):

                    return parsed



            except json.JSONDecodeError:

                log.warning(

                    "Could not parse tool "

                    "arguments: %r",

                    value,

                )



        return {}



    @staticmethod

    def _available_tool_names() -> Set[str]:

        """

        Return registered local tool names.



        Import failure is treated as an empty validation set so this

        module can still be imported during isolated tests.

        """



        try:

            from tool_functions import (

                ToolRegistry,

            )



            registry = ToolRegistry()



            return set(

                registry.list_names()

            )



        except Exception as exc:

            log.warning(

                "Unable to load ToolRegistry "

                "for tool validation: %s",

                exc,

            )



            return set()



    # ------------------------------------------------------------------

    # JSON parsing helpers

    # ------------------------------------------------------------------



    @staticmethod

    def _parse_json_content(

        content: str,

    ) -> Dict[str, Any]:

        cleaned = content.strip()



        fence_match = re.fullmatch(

            r"```(?:json)?\s*(.*?)\s*```",

            cleaned,

            flags=re.DOTALL

            | re.IGNORECASE,

        )



        if fence_match:

            cleaned = (

                fence_match.group(1)

                .strip()

            )



        try:

            parsed = json.loads(

                cleaned

            )



        except json.JSONDecodeError:

            object_match = re.search(

                r"\{.*\}",

                cleaned,

                flags=re.DOTALL,

            )



            if not object_match:

                return {

                    "status": "error",

                    "error": (

                        "No JSON object was found "

                        "in the model response."

                    ),

                }



            try:

                parsed = json.loads(

                    object_match.group(0)

                )



            except json.JSONDecodeError as exc:

                return {

                    "status": "error",

                    "error": (

                        "Model response was not valid "

                        f"JSON: {exc}"

                    ),

                }



        if not isinstance(

            parsed,

            dict,

        ):

            return {

                "status": "error",

                "error": (

                    "Model returned valid JSON, "

                    "but the root value was not "

                    "an object."

                ),

            }



        return {

            "status": "success",

            "data": parsed,

        }
