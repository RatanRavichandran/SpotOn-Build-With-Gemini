"""A single private, push-to-talk Gemini Live question and answer."""
import asyncio
import json
from collections.abc import AsyncIterator, Callable, Iterable
from contextlib import aclosing

from google.genai import types

from agents.checker.agent import CallContext
from backend.live_session import make_genai_client

SYSTEM_INSTRUCTION = "Answer the rep in one or two short sentences, in the language asked, from store data only."


class AskSession:
    def __init__(self, settings, tools: Iterable[Callable], ctx: CallContext, *,
                 connect=None, on_text: Callable[[str], None] = lambda _: None,
                 instruction: str | None = None):
        self._settings = settings
        self._tools = {tool.__name__: tool for tool in tools}
        self._ctx = ctx
        self._connect = connect
        self._on_text = on_text
        self._instruction = instruction  # a document call's own prompt; None keeps the store prompt
        self._connection = None
        self._session = None

    async def open(self) -> None:
        context = json.dumps({"customer_id": self._ctx.customer_id,
                              "product_in_focus": self._ctx.product_in_focus})
        config = types.LiveConnectConfig(
            response_modalities=[types.Modality.AUDIO],
            output_audio_transcription=types.AudioTranscriptionConfig(),
            realtime_input_config=types.RealtimeInputConfig(
                automatic_activity_detection=types.AutomaticActivityDetection(disabled=True)),
            system_instruction=self._instruction or SYSTEM_INSTRUCTION + (
                " Look up the answer with the store tools before speaking. For policy questions, "
                "use check_store_rules first and include the applicable conditions. When a rule "
                "answers the question, answer without another lookup. If the tools do not provide "
                f"the answer, say so. Use this call context only to resolve references: {context}"),
            tools=list(self._tools.values()) or None,
        )
        connect = self._connect or make_genai_client(self._settings).aio.live.connect
        connection = connect(model=self._settings.live_model, config=config)
        self._session = await connection.__aenter__()
        self._connection = connection
        await self._session.send_realtime_input(activity_start=types.ActivityStart())

    async def send(self, pcm: bytes) -> None:
        await self._session.send_realtime_input(
            audio=types.Blob(data=pcm, mime_type="audio/pcm;rate=16000"))

    async def finish(self) -> AsyncIterator[bytes]:
        await self._session.send_realtime_input(activity_end=types.ActivityEnd())
        has_tool_result = not self._tools
        while True:
            requested_tools = answered = False
            async with aclosing(self._session.receive()) as messages:
                async for message in messages:
                    if message.tool_call and message.tool_call.function_calls:
                        responses = [await self._tool_response(call)
                                     for call in message.tool_call.function_calls]
                        await self._session.send_tool_response(function_responses=responses)
                        requested_tools = has_tool_result = True
                    content = message.server_content
                    if content is None:
                        continue
                    if content.interrupted:
                        raise RuntimeError("Ask answer interrupted")
                    if not has_tool_result:
                        continue
                    if content.output_transcription and content.output_transcription.text:
                        self._on_text(content.output_transcription.text)
                    if content.model_turn:
                        for part in content.model_turn.parts or ():
                            blob = part.inline_data
                            if blob and blob.data and blob.mime_type and blob.mime_type.startswith("audio/pcm"):
                                answered = True
                                yield blob.data
            if answered:
                return
            if not requested_tools:
                raise RuntimeError("Ask turn completed without answer audio")
            # Non-blocking tool responses can start another model turn. The caller bounds the wait.

    async def _tool_response(self, call: types.FunctionCall) -> types.FunctionResponse:
        tool = self._tools.get(call.name)
        try:
            result = (await asyncio.to_thread(tool, **(call.args or {})) if tool
                      else {"error": "Unknown store tool"})
        except Exception:
            result = {"error": "Store tool failed"}
        return types.FunctionResponse(id=call.id, name=call.name, response=result)

    async def close(self) -> None:
        connection, self._connection = self._connection, None
        self._session = None
        if connection is not None:
            await connection.__aexit__(None, None, None)
