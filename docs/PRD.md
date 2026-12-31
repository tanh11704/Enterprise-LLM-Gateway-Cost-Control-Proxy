# Enterprise LLM Gateway & Cost-Control Proxy: PRD and engineering backlog

Dec 31, 2026 · @Trần Phước Anh

The gateway gives every internal team one OpenAI-compatible endpoint, and gives the company one place to authenticate, meter, route and cap LLM spend. It ships in five phases, the last of which puts it on AWS and Kubernetes. Phase 1 is a streaming proxy that counts tokens correctly without buffering responses.

## 1. Business context and personas

### Problem statement

Product teams call OpenAI, Anthropic and Gemini directly, each with its own provider keys, retry logic and logging. Nobody can answer three basic questions: who spent what, why did it fail, and what happens when a provider goes down.

- **Uncontrolled cost.** Provider invoices arrive per account, not per team or feature. A runaway loop is found at month end.
- **Key sprawl.** Long-lived provider keys sit in many repositories and CI systems. Rotating one means coordinating every team that copied it.
- **Repeated resilience work.** Each team writes its own timeouts, retries and fallbacks, and most miss mid-stream failures.
- **No common telemetry.** Time to first token (TTFT), error rate and token use are measured differently, or not at all.

### Goals and non-goals

| Goal | Measured by |
| --- | --- |
| Adopt without rewriting app code | A team migrates by changing only base URL, API key and model name |
| Attribute all spend | At least 99.9% of finished requests have a usage record with a team and key |
| Survive a single provider outage | Requests on an alias with a fallback succeed while the primary is down |
| Stop overspend as it happens | Budget is enforced at request time, not at invoice time |

Not in scope: prompt management, model evaluation, fine-tuning, agent orchestration, a chat UI, and any endpoint other than chat completions. The Anthropic adapter comes after Phase 2, once the adapter contract is proven on OpenAI and Gemini.

### Personas

|  | Internal App Developer | Platform Engineer | Engineering Manager / FinOps |
| --- | --- | --- | --- |
| Role | API consumer | Gateway admin and on-call | Budget and audit owner |
| Main job | Ship an AI feature on a stable API | Keep the gateway up, manage keys and routes | Keep spend predictable and explainable |
| Pain today | Different SDKs, errors and stream formats per provider | Leaked keys, no kill switch, blind during outages | One invoice, no owner for any line in it |
| Needs from the gateway | OpenAI-compatible behaviour, clear errors, a request ID to quote | Fast revocation, safe config changes, metrics that name the failing target | Spend per team, key and model, with limits that hold |
| Success looks like | First successful call within 15 minutes of getting a key | A provider outage is a dashboard event, not a page to every team | Ledger agrees with the provider invoice within 2% per month |

## 2. Phased delivery roadmap

A phase starts only when the one it builds on has passed its exit gate. Phase 5 builds on Phase 3, so it may come before Phase 4. Each phase leaves something you can deploy and demo.

![Diagram: Each phase adds one capability to a proxy that already works (delivery roadmap · 5 phases and the state each one adds)](images/chart-7148409e72d2566f.png)

+ Phase 1: Proxy (highlighted) · JSON and SSE relay · Virtual keys · TTFT, token counts · State: Postgres
+ Phase 2: Routing · Provider adapters · Aliases, fallback · Timeouts, breakers · Breakers in memory
+ Phase 3: Budgets · Atomic budgets · Downgrade at 85% · Async cost ledger · Adds Redis, Kafka
+ Phase 4: Savings · Exact-match cache · Semantic cache · PII redaction · Adds a vector index
+ Phase 5: Production platform · Terraform on AWS, Kubernetes, OpenTelemetry, failure drills. May come before Phase 4.
+ Phase 1: Proxy → Phase 2: Routing
+ Phase 2: Routing → Phase 3: Budgets
+ Phase 3: Budgets → Phase 4: Savings

| Phase | In scope | Deliberately left out | Exit gate |
| --- | --- | --- | --- |
| 1. Core proxy and telemetry | `/v1/chat/completions` for JSON and SSE, virtual keys, TTFT, token metering, normalised errors | A second provider, retries, budgets | 500 concurrent streams for 30 minutes with a flat heap; every FR-1xx scenario automated |
| 2. Resilience and routing | OpenAI, Gemini and Mock adapters, aliases, fallback chains, timeouts, circuit breakers | Breaker state shared between instances | With the primary fully down, at least 99.5% of aliased requests succeed through fallback |
| 3. Budgets and ledger | Atomic sliding-window budgets, downgrade at 85%, HTTP 429, async ledger over Kafka, partitioned database, service split | Invoicing and chargeback UI | 200 parallel requests on one key across 2 instances never exceed the limit after settlement; no ledger row lost when an instance is killed |
| 4. Cost and guardrails | Exact cache, semantic cache, PII redaction | Custom classifiers per team | No cross-tenant cache hit in the isolation suite; redaction recall at least 98% on the labelled test set |
| 5. Production platform | AWS with Terraform, Kubernetes, OpenTelemetry, failure drills (section 7) | Multi-region, service mesh, managed Kafka | Built from an empty AWS account by the pipeline; a rolling update under load cuts no stream; five drill reports written |

Phase 1 already needs a scriptable fake upstream for its tests. Phase 2 promotes that test tool to a real `mock` provider that can be routed to.

## 3A. Functional requirements: Phase 1

One rule shapes every requirement below: the **commit point**. It is the moment the gateway sends status 200 to a streaming client.

![Diagram: After the first upstream event, the HTTP status can no longer change (streaming request lifecycle · 5 steps and the commit point)](images/chart-e560495706dd8ad5.png)

+ Authenticate · virtual key
+ Validate · size, JSON, model
+ Call upstream · wait for event 1
+ Relay events · count, flush each
+ Finalise once · log and metrics
+ Commit point: status 200 is sent
+ Failure before commit · Return a real 4xx or 5xx. Fallback is allowed (Phase 2).
+ Failure after commit · Send an error event, close. No fallback.
+ Authenticate → Validate
+ Validate → Call upstream
+ Call upstream → Relay events
+ Relay events → Finalise once

Every request ends in exactly one outcome: `completed`, `rejected`, `client_cancelled`, `upstream_error`, `upstream_truncated`, `timeout` or `gateway_error`.

### FR-101: SSE stream pass-through

**User story:** As an Internal App Developer, I want streamed tokens to reach my app as soon as the provider emits them, so that my users see output immediately.

**Detailed behaviour**

1. When `stream` is `true`, respond with `Content-Type: text/event-stream; charset=utf-8`, `Cache-Control: no-cache` and `X-Accel-Buffering: no`.
2. Hold the client’s status line until the first complete, valid upstream event arrives. That event is the commit point.
3. Forward events in order and flush after each one. Never merge, reorder or delay events to batch them.
4. Parse by SSE event, not by network read. One read can hold half an event or several events.
5. Forward the `data` payload unchanged, including fields the gateway does not recognise. FR-105 defines the single exception.
6. End a successful stream with `data: [DONE]`.
7. Keep at most 64 KiB of buffered data per stream. If the client reads slowly, slow down reading from upstream.
8. After commit, send an SSE comment (`: keep-alive`) after every 15 s of silence. This keeps intermediaries open and reveals dead clients.

**Edge cases and failure scenarios**

| Case | Required behaviour |
| --- | --- |
| Client disconnects mid-stream | Cancel the upstream call within 1 s of detecting it. Outcome `client_cancelled`. Record partial usage. Do not log it as an error. |
| Client disconnects before the first event | There may be nothing to write, so detection can be late. The first-token timeout bounds the wait. |
| Malformed JSON in one event | Stop. Send an error event with code `upstream_malformed_event`, then close. Never skip it silently, because the answer would be missing text. |
| Upstream drops after 50% of the tokens | Send an error event with code `upstream_truncated` and close without `[DONE]`. Never retry: a second answer would not continue the first. |
| A multi-byte character is split across two reads | Decode only complete events. Vietnamese text and emoji must arrive intact. |
| Upstream closes cleanly with a `finish_reason` but no `[DONE]` | Treat as `completed`, add `[DONE]`, and increment an anomaly counter. |
| Upstream returns 200 and its first event is an error object | Nothing is committed yet, so return a real HTTP error under FR-106. |
| Client stops reading but keeps the socket open | Close after a write has been stalled for 30 s. Outcome `client_cancelled`. |
| A single event is larger than 64 KiB (configurable) | Stop with `upstream_malformed_event`. An unbounded line is a memory risk. |

**Acceptance criteria**

```gherkin
Feature: FR-101 SSE stream pass-through

  Scenario: Events are relayed as they arrive
    Given the upstream emits 20 content events, 100 ms apart
    When a client sends a valid request with "stream": true
    Then the client receives the 20 events in the original order
    And each event reaches the client within 50 ms of upstream emission
    And the last line received is "data: [DONE]"

  Scenario: Client disconnects mid-stream
    Given a client has received 5 of 200 events
    When the client closes the connection
    Then the upstream connection is closed within 1 second of detection
    And one completion record exists with outcome "client_cancelled"

  Scenario: Upstream drops halfway
    Given the upstream closes the socket after 50 of 100 events
    When the gateway detects the closed socket
    Then the client receives an error event with code "upstream_truncated"
    And the client does not receive "data: [DONE]"
    And the upstream has received exactly 1 request

  Scenario: Malformed event before commit
    Given the first upstream event contains invalid JSON
    When a client sends a valid streaming request
    Then the client receives HTTP 502 with code "upstream_malformed_event"

  Scenario: Multi-byte text is split across reads
    Given the upstream sends "Đà Nẵng 🌉" with every byte in a separate write
    When the client reassembles the stream
    Then the text equals "Đà Nẵng 🌉"
```

### FR-102: Non-streaming pass-through

**User story:** As an Internal App Developer, I want ordinary JSON completions through the same endpoint, so that batch jobs and SDK defaults work unchanged.

**Detailed behaviour**

1. When `stream` is absent or `false`, return one JSON body with the upstream’s status 200 and payload.
2. Buffer the body only up to 256 KiB. This lets the gateway read `usage` and set `X-Token-Usage` before it sends headers.
3. Above 256 KiB, stream the body through, leave out `X-Token-Usage`, and still read `usage` from the bytes as they pass.
4. Preserve unknown fields, field values and number precision.
5. Never forward hop-by-hop headers, `Set-Cookie`, or provider organisation headers.

This is the one place Phase 1 buffers a response. In a JSON body, `usage` usually comes last, while headers go out first. Without bounded buffering the header could not exist.

**Edge cases and failure scenarios**

| Case | Required behaviour |
| --- | --- |
| Upstream returns 200 with an HTML page | Return 502 `upstream_malformed_response`. Never relay the HTML. |
| Body ends before the declared length | Return 502 `upstream_truncated` if nothing was sent. Otherwise abort the connection so the client sees a failure. |
| `usage` is missing | Return the body unchanged and use the FR-105 estimate, marked as estimated. |
| Upstream sends a compressed body | Decompress before metering, and apply the 256 KiB limit to the decompressed size. |
| Generation takes 90 s with no bytes | Wait up to the 120 s total timeout. Document that load balancers in front need a longer idle timeout. |

**Acceptance criteria**

```gherkin
Feature: FR-102 Non-streaming pass-through

  Scenario: Successful JSON completion
    Given the upstream returns a completion with 13 prompt and 20 completion tokens
    When a client sends a valid request without "stream"
    Then the client receives HTTP 200 and an equivalent JSON body
    And X-Token-Usage is "prompt=13;completion=20;total=33;source=provider"

  Scenario: Response is larger than the buffer limit
    Given the upstream returns a 2 MiB JSON body
    When the client reads the response
    Then the full body is delivered
    And X-Token-Usage is absent
    And the completion record contains the provider's token counts

  Scenario: Upstream returns HTML with status 200
    Given the upstream returns HTTP 200 with Content-Type "text/html"
    When a client sends a valid request
    Then the client receives HTTP 502 with code "upstream_malformed_response"
```

### FR-103: Virtual API key authentication

**User story:** As a Platform Engineer, I want each app to use its own revocable gateway key, so that provider keys never leave the gateway and every request has an owner.

**Detailed behaviour**

1. Accept the key only as `Authorization: Bearer <key>`.
2. Key format: `gwk_<live|test>_<key id>_<secret>`. The key ID is 12 base62 characters and is safe to log. The secret is 43 base62 characters, about 256 bits, from a secure random source.
3. Store the key ID and an HMAC-SHA-256 of the secret, using a server-side pepper. Show the full key once, at creation.
4. Look up by key ID, then compare digests in constant time.
5. Each key has a team, an environment, allowed models, a status and an optional expiry.
6. Cache lookups for at most 30 s. A revoked key must therefore stop working within 30 s on every instance.
7. Replace the client’s `Authorization` header with the provider credential. The virtual key must never reach a provider.
8. Return the same 401 message for missing, malformed, unknown, revoked and expired keys. Record the real reason in the log only.

A slow password hash such as bcrypt is unnecessary here. The secret is random and long, so guessing is not practical, and a slow hash would add latency to every request.

**Edge cases and failure scenarios**

| Case | Required behaviour |
| --- | --- |
| Key database is down, key is cached | Keep serving the cached entry for up to 5 minutes past its expiry. Raise an alert. |
| Key database is down, key is not cached | Return 503 `auth_unavailable`, never 401. A 401 would send developers hunting for a key problem that does not exist. |
| Key is revoked during a stream | Let the stream finish, up to the 300 s limit. Reject the next request. |
| Flood of random invalid keys | Reject malformed keys without a database call. Cache unknown key IDs for 5 s in a bounded cache. |
| Developer sends a real provider key by mistake | Return 401. Never log or echo the value, not even a prefix. |
| Key sent in the query string | Return 401 and strip the query string from access logs. |

**Acceptance criteria**

```gherkin
Feature: FR-103 Virtual API key authentication

  Scenario: Valid key
    Given an active key owned by team "search" that allows "gpt-4o-mini"
    When a client calls the endpoint with that key and model
    Then the request reaches the upstream with the provider credential
    And no upstream header or body contains the virtual key
    And the completion record has team "search"

  Scenario: Revoked key on two instances
    Given a key was used successfully on instances A and B
    When an admin revokes the key
    Then after 30 seconds both instances return HTTP 401 with code "invalid_api_key"

  Scenario: Model is not allowed
    Given an active key that allows only "gpt-4o-mini"
    When a client requests "gpt-4o"
    Then the client receives HTTP 403 with code "model_not_allowed"
    And the upstream receives no request

  Scenario: Key store is unavailable
    Given the key database is unreachable and the key is not cached
    When a client calls the endpoint with that key
    Then the client receives HTTP 503 with code "auth_unavailable"
```

### FR-104: TTFT and latency measurement

**User story:** As a Platform Engineer, I want TTFT measured the same way for every provider, so that I can tell a slow model from a slow gateway.

**Detailed behaviour**

1. `ttft_ms` runs from receiving the full request to flushing the first **meaningful** event to the client.
2. A meaningful event has non-empty content, a refusal, or a tool-call delta. An event with only `role` does not count.
3. `upstream_ttft_ms` runs from sending the upstream request to receiving that same event.
4. `gateway_overhead_ms` is the difference between the two.
5. Also record `duration_ms` and the longest gap between two events, `max_inter_event_ms`.
6. Use a monotonic clock for durations. Use wall-clock time only for timestamps.
7. Non-streaming requests have no TTFT. Record it as absent, never as 0.

**Edge cases and failure scenarios**

| Case | Required behaviour |
| --- | --- |
| The first event has only `role` and arrives 2 s before the text | Measure TTFT at the text event. |
| The response contains only a tool call | The first tool-call delta sets TTFT. |
| The stream fails before any meaningful event | Leave TTFT absent and count the request under its failure outcome. |
| Several choices are requested (`n` is above 1) | The first meaningful event from any choice sets TTFT. |
| The system clock jumps during a stream | Durations are unaffected and never negative. |

**Acceptance criteria**

```gherkin
Feature: FR-104 TTFT measurement

  Scenario: Role-only event does not count
    Given the upstream sends a role-only event at 100 ms
    And the upstream sends the first text event at 800 ms
    When the stream completes
    Then upstream_ttft_ms is between 800 and 850

  Scenario: Non-streaming request
    Given a client sends a request without "stream"
    When the request completes
    Then the completion record has no ttft_ms value
    And the TTFT histogram count is unchanged

  Scenario: Stream fails before any text
    Given the upstream sends a role-only event and then closes the socket
    When the gateway finalises the request
    Then ttft_ms is absent
    And the outcome is "upstream_truncated"
```

### FR-105: Token metering without full buffering

**User story:** As an Engineering Manager, I want accurate token counts for every request, including failed ones, so that team costs match the invoice.

**Detailed behaviour**

1. The provider’s own `usage` is the source of truth. An estimate is only a fallback.
2. On every streaming request, set `stream_options.include_usage` to `true` upstream. OpenAI then sends one extra event before `[DONE]` with an empty `choices` array and the totals ([SDK reference](https://rubydoc.info/github/openai/openai-ruby/OpenAI/Models/Chat/ChatCompletionStreamOptions)).
3. If the client did not ask for usage, do not forward that extra event. All other events go through unchanged, even those carrying `"usage": null`.
4. If usage never arrives, estimate it. Count prompt tokens from the request and output tokens from the text relayed so far.
5. Count output incrementally. Keep only a running total and a text tail of at most 1 KiB, because a token can span two events.
6. Label every count with a source: `provider`, `estimated` or `unavailable`.
7. Record prompt, completion, cached prompt and reasoning tokens separately when the provider reports them.
8. Finalise exactly once per request, however it ends.

**Edge cases and failure scenarios**

| Case | Required behaviour |
| --- | --- |
| The `usage` event is missing | Use the estimate, mark it `estimated`, and increment `gateway_usage_missing_total`. |
| Client cancels mid-stream | The totals never arrive, so estimate from the relayed text. The provider may bill for more than was relayed. |
| One event holds several tokens | Never count events as tokens. |
| Model uses hidden reasoning tokens and the stream is cut | They were never visible, so the estimate is too low. Mark it `estimated`. Do not guess. |
| Usage arrives, then the socket fails before `[DONE]` | Keep the provider’s numbers. The outcome follows FR-101. |
| Client disconnect and upstream failure happen together | The first terminal event wins. The second one must not create another record. |
| Upstream rejects `stream_options` as unknown | Return the upstream’s 400. Turn injection off through that provider’s configuration. |

**Acceptance criteria**

```gherkin
Feature: FR-105 Token metering

  Scenario: Client did not request usage
    Given a client sends a streaming request without "stream_options"
    When the upstream sends a final usage event of 13 prompt and 20 completion tokens
    Then the completion record has 13 and 20 tokens with source "provider"
    And the client receives no event with an empty "choices" array

  Scenario: Client requested usage
    Given a client sets "stream_options": {"include_usage": true}
    When the stream completes
    Then the client receives the usage event before "data: [DONE]"

  Scenario: Usage is missing
    Given the upstream completes without a usage event
    When the gateway finalises the request
    Then the token source is "estimated"
    And the estimate is within 5% of the reference tokenizer for that model

  Scenario: Memory stays bounded
    Given the upstream streams a 10 MiB completion
    When the stream is relayed
    Then retained memory for that stream never exceeds 64 KiB

  Scenario: Two terminal events race
    Given the client disconnects at the same moment the upstream fails
    When this is repeated 1000 times
    Then exactly 1000 completion records exist
```

### FR-106: Request validation and error normalisation

**User story:** As an Internal App Developer, I want every failure in one documented format with a request ID, so that I know whether to fix my request, retry or ask the platform team.

**Detailed behaviour**

1. Check in this order: authentication, body size, JSON syntax, required fields, model permission. Reject before any upstream call.
2. Accept request bodies up to 2 MiB.
3. Validate only what the gateway needs: `model`, `messages`, `stream` and `stream_options`. Forward every other field as is, so new provider features work without a gateway release.
4. Return all errors in the format defined in section 5, always with `X-Gateway-Request-Id`.
5. Apply these Phase 1 timeouts: connect 2 s, first event 30 s, gap between events 20 s, total 300 s for streams and 120 s for JSON.
6. Phase 1 makes no retries. Many client SDKs already retry, and a second layer would multiply load during an outage.

**Edge cases and failure scenarios**

| Case | Required behaviour |
| --- | --- |
| Upstream returns 401 because the provider key expired | Return 502 `upstream_auth_failed` and page the platform team. Never pass on a 401, because the developer’s own key is fine. |
| Upstream returns 429 | Return 429 `upstream_rate_limited` and keep a valid `Retry-After`. |
| Upstream returns 429 because the provider account has no credit | Return 502 `upstream_quota_exhausted`. Waiting will not help. |
| Chunked request body has no `Content-Length` and exceeds 2 MiB | Stop reading at the limit and return 413. |
| Upstream error text contains an account ID or part of a key | Pass on only messages for 400-class request errors, after redaction. Replace all others with a gateway message. |
| `seed` is larger than a JavaScript-safe integer | Forward the exact digits. |

**Acceptance criteria**

```gherkin
Feature: FR-106 Validation and error normalisation

  Scenario: Provider credential has expired
    Given the upstream returns HTTP 401
    When a client sends a request with a valid virtual key
    Then the client receives HTTP 502 with code "upstream_auth_failed"
    And the body does not contain the upstream error text

  Scenario: Oversized body
    Given a client streams a 3 MiB request body without Content-Length
    When 2 MiB has been read
    Then the client receives HTTP 413 with code "request_too_large"
    And the upstream receives no request

  Scenario: Unknown field is preserved
    Given a request contains the field "future_option": {"a": 1}
    When the gateway forwards the request
    Then the upstream receives "future_option": {"a": 1}

  Scenario: First event never arrives
    Given the upstream accepts the request and sends nothing
    When 30 seconds pass
    Then the client receives HTTP 504 with code "upstream_timeout"
```

## 3B. Functional requirements: Phase 2

Phase 2 adds choice. An **alias** such as `tier-fast` names an ordered list of **targets**, and each target is one provider plus one model.

### FR-201: Provider adapter contract (OpenAI, Gemini)

**User story:** As an Internal App Developer, I want Gemini models to answer in the OpenAI format, so that I can switch models without changing code.

**Detailed behaviour**

1. The gateway core knows only the OpenAI format. Each adapter translates requests, responses, stream events, usage and errors.
2. Each adapter declares its capabilities: streaming, tools, JSON schema output, image input, `n` above 1, and maximum context size.
3. Each adapter classifies failures into one shared set: `invalid_request`, `auth`, `rate_limited`, `quota_exhausted`, `server_error`, `timeout`, `connection` and `malformed`. Routing and breakers depend only on this set.
4. If a request needs something the adapter cannot express, return 400 `unsupported_feature` and name the field. Never drop a field silently.
5. Every adapter must pass the same contract test suite.

Gemini mapping rules:

| OpenAI concept | Gemini behaviour | Rule |
| --- | --- | --- |
| `system` message | Separate system instruction | Join several system messages in order, separated by a blank line |
| `assistant` role | `model` role | Rename, and merge neighbouring messages with the same role |
| `max_tokens`, `stop` | Generation config | Map directly |
| `prompt_tokens` | [`promptTokenCount`](https://ai.google.dev/api/generate-content) | Copy |
| `completion_tokens` | `candidatesTokenCount` and `thoughtsTokenCount` | Add both, and report thoughts as reasoning tokens |
| `finish_reason` | Provider-specific values | Normal stop to `stop`, token limit to `length`, safety reasons to `content_filter` |
| `data: [DONE]` | Not part of the format | The adapter adds it after a clean finish |

**Edge cases and failure scenarios**

| Case | Required behaviour |
| --- | --- |
| Gemini blocks the prompt and returns [no candidates](https://ai.google.dev/api/generate-content) | Return 200 with empty content and `finish_reason: "content_filter"`. Do not fall back, because another provider would be used to dodge a safety decision. |
| Usage appears in several stream events | Keep the last value. Never add them up. |
| Provider returns a tool call without an ID | Create a stable ID, and map it back when the tool result arrives. |
| Unknown finish reason from a new API version | Map to `stop`, log the raw value, and increment an anomaly counter. |
| Provider key could be sent as a URL parameter | Always send it in a header. URLs end up in logs and traces. |

**Acceptance criteria**

```gherkin
Feature: FR-201 Provider adapters

  Scenario Outline: One contract for every provider
    Given the target uses the <provider> adapter
    When a client sends the standard streaming test request
    Then every event is a valid OpenAI chat.completion.chunk
    And the stream ends with "data: [DONE]"
    And the token source is "provider"

    Examples:
      | provider |
      | openai   |
      | gemini   |
      | mock     |

  Scenario: Reasoning tokens are counted
    Given Gemini reports 10 prompt, 20 candidate and 30 thought tokens
    When the gateway normalises usage
    Then prompt_tokens is 10 and completion_tokens is 50
    And reasoning tokens are 30

  Scenario: Unsupported field
    Given the target does not support "logit_bias"
    When a client sends "logit_bias" directly to that model
    Then the client receives HTTP 400 with code "unsupported_feature"
    And the error param is "logit_bias"
```

### FR-202: Model alias routing

**User story:** As a Platform Engineer, I want teams to call `tier-fast` or `tier-smart` instead of a specific model, so that I can upgrade or move models without a change in any app.

**Detailed behaviour**

1. Resolve `model` as an alias first, then as a concrete model name. An alias may not have the same name as a concrete model.
2. An alias has an ordered list of 1 to 5 targets. The first healthy, capable target wins.
3. A concrete model name is a promise. It goes to that model only and never falls back.
4. Check key permission against the name the client sent. Permission for an alias covers all its targets.
5. Return the concrete model in the body’s `model` field and in `X-Upstream-Model`.
6. A route change applies to new requests within 10 s on every instance, without a restart. Running requests keep the version they started with.
7. Every route change creates a new version, with author and time. Any earlier version can be restored.

**Edge cases and failure scenarios**

| Case | Required behaviour |
| --- | --- |
| Two admins edit the same alias at once | The second write fails with 412, because its `If-Match` version is old. |
| The new config names a model that does not exist | Reject on write if the model is not in the registry. |
| The config store is down at startup | Start from the last known good copy on disk. With no copy, stay not ready. |
| The first target cannot serve images but the request has one | Skip that target before calling it. Skipping does not affect its breaker. |
| No target can serve the request | Return 400 `unsupported_feature`, not 503. Retrying cannot help. |

**Acceptance criteria**

```gherkin
Feature: FR-202 Model alias routing

  Scenario: Alias resolves to its first target
    Given "tier-fast" lists "openai/gpt-4o-mini" and then "gemini/gemini-flash"
    And both targets are healthy
    When a client requests model "tier-fast"
    Then X-Upstream-Provider is "openai"
    And the body field "model" is the concrete upstream model

  Scenario: Route change during a stream
    Given a stream is running on route version 7
    When an admin publishes version 8
    Then the running stream completes on version 7
    And within 10 seconds new requests use version 8

  Scenario: Concurrent edits
    Given two admins have read version 7
    When both submit a change with If-Match "7"
    Then one receives HTTP 200 and the other receives HTTP 412
```

### FR-203: Automatic fallback chains

**User story:** As an Internal App Developer, I want the gateway to try another model when one fails, so that a provider outage does not become my outage.

**Detailed behaviour**

1. Fallback is allowed only **before the commit point**.
2. Make at most 3 attempts per request, and never try the same target twice.
3. All attempts share one 45 s pre-commit deadline. Start another attempt only if at least 2 s remain.
4. Decide by failure class:

| Failure class | Fall back? | Counts against the breaker? |
| --- | --- | --- |
| `connection`, `timeout`, `server_error`, `malformed` | Yes | Yes |
| `rate_limited` | Yes | No. The target cools down for `Retry-After`, up to 60 s |
| `auth`, `quota_exhausted` | Yes, and alert the platform team | Yes |
| `invalid_request` | No. Return the 400 | No |
| Client disconnect | No | No |

5. Log every attempt with its target, failure class and duration. Set `X-Gateway-Attempts` on the response.
6. If every attempt fails, return the error of the last attempt.

**Edge cases and failure scenarios**

| Case | Required behaviour |
| --- | --- |
| Target 1 fails after 5 relayed tokens | No fallback. Send `upstream_truncated`. |
| Target 1 sends its first event just after its timeout | Its result is discarded. Cancel it before target 2 starts, so that two streams never mix. |
| The fallback model has a smaller context window | Skip it if estimated prompt tokens plus `max_tokens` do not fit. |
| Client disconnects between two attempts | Do not start the next attempt. |
| A timed-out attempt is still billed by its provider | Record it as an attempt with estimated prompt tokens. Otherwise the ledger will not match the invoice. |
| A full outage moves all traffic to target 2 | Target 2 may hit its rate limit. Limit concurrency per target and return 503 when it is full. |

**Acceptance criteria**

```gherkin
Feature: FR-203 Fallback chains

  Scenario: Primary returns a server error
    Given target 1 returns HTTP 500 and target 2 is healthy
    When a client sends a streaming request to "tier-fast"
    Then the client receives HTTP 200 and a complete stream from target 2
    And X-Gateway-Attempts is "2"

  Scenario: Failure after commit
    Given target 1 fails after 5 text events
    When the gateway detects the failure
    Then the client receives an error event with code "upstream_truncated"
    And target 2 receives no request

  Scenario: Invalid request does not fall back
    Given target 1 returns HTTP 400 for an invalid parameter
    When the gateway receives that response
    Then the client receives HTTP 400
    And target 2 receives no request

  Scenario: Shared deadline
    Given three targets accept the connection and never respond
    When a client sends a request to the alias
    Then the client receives HTTP 504 within 46 seconds
```

### FR-204: Timeout policy

**User story:** As a Platform Engineer, I want separate timeouts for each stage of a call, so that dead connections fail fast while long answers can finish.

**Detailed behaviour**

| Timeout | Default | Measures | If exceeded |
| --- | --- | --- | --- |
| Connect | 2 s | TCP and TLS setup | Fall back |
| First event | 10 s `tier-fast`, 30 s `tier-smart` | Request sent to first valid event | Fall back |
| Idle | 20 s | Gap between two upstream events | Error event, close |
| Total, stream | 300 s | Whole request | Error event, close |
| Total, JSON | 120 s | Whole request | 504 |

1. An alias can override each value within limits set by the platform team.
2. An attempt’s timeout is the smaller of its own limit and what remains of the 45 s deadline.
3. For JSON requests, the total timeout replaces the first-event timeout and the 45 s deadline. A JSON request falls back only if its attempt fails with time to spare.

**Edge cases and failure scenarios**

| Case | Required behaviour |
| --- | --- |
| A reasoning model thinks for 60 s before its first event | The alias needs a longer first-event limit and pre-commit deadline. Otherwise every request fails. |
| Upstream sends only comments or pings | They reset the idle timer, but they do not count as a first event. The total timeout still applies. |
| A slow client blocks the relay for 25 s | Pause the upstream idle timer while the gateway is not reading. The provider is not at fault. |
| Timeout and success happen at the same instant | One terminal state wins atomically. The loser changes nothing. |

**Acceptance criteria**

```gherkin
Feature: FR-204 Timeouts

  Scenario: Idle timeout after commit
    Given the upstream sends 10 events and then stays silent
    When 20 seconds pass without an event
    Then the client receives an error event with code "upstream_timeout"
    And the upstream connection is closed

  Scenario: A long but healthy stream
    Given the upstream sends one event per second for 200 seconds
    When the client reads the stream
    Then the stream completes without a timeout

  Scenario: Slow client is not blamed on the provider
    Given the client stops reading for 25 seconds and then resumes
    When the stream completes
    Then the outcome is "completed"
    And the target's breaker has recorded no failure
```

### FR-205: Circuit breakers

**User story:** As a Platform Engineer, I want the gateway to stop calling a failing target, so that requests do not each wait for a timeout and the provider can recover.

**Detailed behaviour**

1. Keep one breaker per provider and model pair. One bad model must not block the provider’s other models.
2. Evaluate the last 50 calls, once there are at least 20.
3. Open at a failure rate of 50% or more, or when 80% or more of the calls were slow. A call is slow if TTFT exceeds 80% of the first-event timeout.
4. While open, skip the target at once. Stay open for 30 s.
5. Then go half-open and allow 5 trial calls. Three successes close the breaker. Three failures open it again.
6. If every target is open, return 503 `no_healthy_upstream` with `Retry-After` set to the shortest remaining open time.
7. State is per instance in Phase 2. Emit a log event and a metric on each change.

**Edge cases and failure scenarios**

| Case | Required behaviour |
| --- | --- |
| Client disconnects during a half-open trial | Give the trial slot back without a result. A leaked slot leaves the breaker half-open forever. |
| One team sends many invalid requests | 400 errors do not count. One team must not open the breaker for all. |
| The stream fails after commit | Count it as a failure when it ends, even though the call began well. |
| Low traffic, 3 calls and 3 failures | Stay closed below 20 calls. Fallback already protects these users. |
| 100 requests arrive at the moment of half-open | Exactly 5 become trials. The rest go to the next target. |

**Acceptance criteria**

```gherkin
Feature: FR-205 Circuit breakers

  Scenario: Breaker opens
    Given target 1 has 20 recorded calls, of which 10 failed
    When the next request arrives for the alias
    Then target 1 receives no request
    And target 2 serves it with less than 10 ms of added delay

  Scenario: Half-open limits trials
    Given the breaker for target 1 has been open for 30 seconds
    When 100 requests arrive at the same time
    Then target 1 receives exactly 5 requests

  Scenario: Cancelled trial returns its slot
    Given 5 trial calls are running in half-open state
    When one client disconnects
    Then one more trial call is allowed
    And neither success nor failure is recorded for the cancelled call

  Scenario: All targets are open
    Given all breakers for "tier-fast" are open, with 12 and 25 seconds left
    When a client requests "tier-fast"
    Then the client receives HTTP 503 with code "no_healthy_upstream"
    And Retry-After is "12"
```

### FR-206: Mock provider with fault injection

**User story:** As a Platform Engineer, I want a built-in fake provider that fails on command, so that I can test resilience without paying for tokens or waiting for an outage.

**Detailed behaviour**

1. `mock` is a normal provider with an adapter, a breaker and metrics.
2. A scenario name sets its behaviour: `ok`, `slow_first_event`, `drop_midway`, `malformed_event`, `missing_usage`, `http_500`, `rate_limited`, `split_bytes` and `hang`.
3. Latency, event count, event interval and token totals are configurable. The same input gives the same output.
4. Disable it by default in production.

**Edge cases and failure scenarios**

| Case | Required behaviour |
| --- | --- |
| A production route points to `mock` | Reject the route on write unless an explicit flag is set. |
| Unknown scenario name | Return 400 with the list of valid names. Never default to `ok`, or tests pass for the wrong reason. |
| Load test with 500 streams | Must run as a separate process, so it does not take CPU from the gateway under test. |

**Acceptance criteria**

```gherkin
Feature: FR-206 Mock provider

  Scenario: Drop halfway
    Given a mock target uses scenario "drop_midway" with 100 events
    When a client streams from it
    Then the client receives 50 text events and then "upstream_truncated"

  Scenario: Blocked in production
    Given the environment is "production" and the mock flag is off
    When an admin saves a route with a mock target
    Then the admin receives HTTP 422 with code "invalid_route"
```

## 3C. Phase 3 and 4 requirements in outline

These are the rules that must hold. Write full edge cases and Gherkin when Phase 2 passes its gate, because what you learn there will change the details.

| ID | Requirement | Rules that must hold | Hardest case |
| --- | --- | --- | --- |
| FR-301 | Atomic budget enforcement | Reserve estimated cost before the call, then settle with actual cost. Check and reserve in one atomic step. Sliding windows: tokens per minute, cost per 24 hours, cost per 30 days. | An instance dies while holding a reservation. Reservations expire after 10 minutes. |
| FR-302 | Downgrade at 85% | When spend plus reservations reach 85%, route aliases to their configured cheaper alias. Set `X-Gateway-Downgraded-From`. Never downgrade a concrete model name. | Spend moves around 85% and quality flips on each request. Return to normal only below 80%. |
| FR-303 | HTTP 429 handling | Return `budget_exhausted` or `rate_limit_exceeded`, with `Retry-After` computed from the window. Reject before any upstream call. | A 30-day budget gives a `Retry-After` of days, while SDKs retry within seconds. The rejection path must be very cheap. |
| FR-304 | Async usage ledger | The ledger never delays a response. Delivery is at least once, and writes are idempotent on request ID plus attempt number. Store money as integer micro-dollars, with the price version used. | The queue is down. Spill to local disk, alert, and replay without duplicates. |
| FR-401 | Exact-match cache | The key is a hash of team, resolved model and normalised body. Only for `temperature: 0` or explicit opt-in. Never cache truncated, filtered or failed answers. | 100 identical requests arrive at once. One calls upstream and the others wait for it. |
| FR-402 | Semantic cache | Opt-in per route and always scoped to one team. Compare only when system prompt, model and tools match exactly. | “Cancel my order” and “Do not cancel my order” are close in vector space. Measure the false-hit rate before enabling. |
| FR-403 | PII redaction | Redact before the request leaves the gateway, before caching and before logging. If the detector fails, block the request on routes marked sensitive. | A placeholder is split across two stream events and must be restored to the original value. |

Two consequences for earlier phases:

- Phase 1’s exactly-once completion record becomes the ledger event in FR-304. Give it a stable schema from the start.
- Phase 2’s per-attempt records are what make FR-301 settle correctly after a fallback.

## 4. Non-functional requirements, SLIs and SLOs

All numbers are starting targets. Measure on one reference instance (2 vCPU, 1 GiB container, 512 MiB heap) and adjust them after TICKET-06.

**Reference load:** 500 concurrent streams, 50 new requests per second, 10 s per stream, 20 events per second per stream. That is 10,000 relayed events per second.

### Latency overhead

Overhead is time added by the gateway. Upstream time is always subtracted.

| SLI | p50 | p95 | p99 |
| --- | --- | --- | --- |
| Time to first token overhead, cached key | 5 ms | 15 ms | 30 ms |
| Time to first token overhead, key read from database | 10 ms | 30 ms | 60 ms |
| Delay per relayed event | 1 ms | 3 ms | 10 ms |
| Non-streaming overhead | 5 ms | 20 ms | 40 ms |
| Extra cost of the Phase 3 budget check | 1 ms | 3 ms | 8 ms |

### Reliability and accuracy

| SLI | SLO | Notes |
| --- | --- | --- |
| Availability: valid requests without a gateway-caused failure | 99.9% over 30 days | An error budget of about 43 minutes. Upstream failures are tracked separately. |
| Aliased requests that succeed during a single-provider outage | 99.5% | From Phase 2 |
| Finished requests with exactly one completion record | 99.99% | Zero duplicates allowed |
| Completed requests with `source=provider` | 99% | A drop means a provider changed its format |
| Error of estimated token counts | Within 5% | Visible text only |
| Upstream call cancelled after a client disconnect is detected | p99 under 1 s | Otherwise you pay for tokens nobody reads |

Burn-rate alerts: page at 14.4 times the normal rate over 1 hour, and open a ticket at 3 times over 24 hours.

### Concurrency and memory

| Resource | Limit per instance | When reached |
| --- | --- | --- |
| Requests in flight | 600 | 503 `gateway_overloaded`, `Retry-After: 1` |
| Buffer per stream | 64 KiB | Slow down upstream reads |
| Buffered JSON response | 256 KiB each | Stream it through instead |
| Request bodies held in memory, all requests | 128 MiB | 503 `gateway_overloaded` |
| Platform threads | 100, whatever the stream count | Fails the load test |

The worst case is 150 MiB of buffered JSON responses plus 128 MiB of request bodies, about 280 MiB of a 512 MiB heap. Do not parse message content into a full object tree. A parsed tree can be several times larger than its bytes.

- **Soak gate:** in 30 minutes at reference load, heap after garbage collection grows by less than 5%.
- **Thread pinning:** no pinning event above 20 ms during the soak test. On Java 21, a virtual thread that blocks inside a `synchronized` block holds its carrier thread. [JEP 491](https://openjdk.org/jeps/491) removes nearly all such cases, but only [from JDK 24](https://openjdk.org/projects/jdk/24/). Check JDBC drivers, HTTP clients and log appenders as well as your own code.
- **Finding it:** record the `jdk.VirtualThreadPinned` JFR event in every load test.
- **Pool sizing:** virtual threads remove the thread limit, not the database limit. Never hold a database connection while a stream is running.
- **Shutdown:** on a deploy, become not ready, accept nothing new, and let running streams finish for up to 300 s.

### Security

| Area | Requirement |
| --- | --- |
| Virtual keys | Store only the key ID and the HMAC digest. Show the secret once. Support rotation with a 24-hour overlap. |
| Provider credentials | Read from a secret manager or environment. Never from the repository, the database or a config response. Rotate without a restart. |
| Payload logging | Prompts, completions, tool arguments and embedded files are never logged, at any log level. |
| Debug capture | Allowed per key for at most 1 hour, encrypted, with an audit record. Not part of Phase 1. |
| Redaction | `Authorization`, provider key headers and query strings are removed before logging. A test scans all logs for planted secrets. |
| Upstream addresses | Only from an allowlist. A client can never supply a URL. |
| Admin API | Separate port and separate credentials. Every change is audited with actor, time, old and new value. |
| Transport | TLS 1.2 or later on both sides, with certificate checks always on. |

### Observability

Each finished request writes one JSON log line, `request.completed`. This is a stable contract, because Phase 3 builds the ledger from it.

| Field | Example | Notes |
| --- | --- | --- |
| `event`, `schema_version`, `timestamp` | `request.completed`, `1` | Timestamp in UTC |
| `request_id`, `trace_id` | `req_01J...` | Generated by the gateway |
| `team_id`, `virtual_key_id` | `search` | Key ID only, never the secret |
| `requested_model`, `upstream_provider`, `upstream_model` | `tier-fast`, `openai` |  |
| `route_version`, `attempts` | `7`, `2` | From Phase 2 |
| `stream`, `http_status`, `outcome`, `error_code` | `true`, `200`, `upstream_truncated` | Status can be 200 on a failed stream, so alert on `outcome` |
| `ttft_ms`, `upstream_ttft_ms`, `gateway_overhead_ms`, `duration_ms`, `max_inter_event_ms` | `812` | Absent if not measured |
| `prompt_tokens`, `completion_tokens`, `cached_prompt_tokens`, `reasoning_tokens`, `usage_source` | `13`, `20`, `provider` |  |

**Tracing:** accept and pass on W3C `traceparent`. Use one span for the request and one child span per upstream attempt. Record first event and commit as span events. Create no span per token.

| Metric | Type | Labels |
| --- | --- | --- |
| `gateway_requests_total` | Counter | team, model, provider, outcome |
| `gateway_ttft_seconds`, `gateway_overhead_seconds` | Histogram | model, provider |
| `gateway_tokens_total` | Counter | team, model, direction, source |
| `gateway_active_streams` | Gauge | provider |
| `gateway_usage_missing_total`, `gateway_stream_anomalies_total` | Counter | provider, reason |
| `gateway_upstream_attempts_total` | Counter | provider, model, failure\_class |
| `gateway_breaker_state` | Gauge | provider, model |

Never use request ID, key ID or a client-supplied model name as a metric label. Unknown models use the value `other`. Otherwise one client can create unlimited time series.

## 5. API contract and custom headers

| Method and path | Purpose | Phase | Success |
| --- | --- | --- | --- |
| `POST /v1/chat/completions` | Chat completion, JSON or SSE | 1 | 200 |
| `POST /admin/v1/virtual-keys` | Create a key | 1 | 201 |
| `GET /admin/v1/virtual-keys?team_id=` | List key metadata | 1 | 200 |
| `DELETE /admin/v1/virtual-keys/{key_id}` | Revoke a key | 1 | 204 |
| `PUT /admin/v1/routes/{alias}` | Create or replace a routing policy | 2 | 201 or 200 |
| `GET /admin/v1/routes/{alias}` | Read a policy and its `ETag` | 2 | 200 |

### Response headers

| Header | Example | When it is sent |
| --- | --- | --- |
| `X-Gateway-Request-Id` | `req_01JH2V7Q...` | Always, including errors. Always generated by the gateway. |
| `X-Upstream-Provider` | `openai` | When an upstream produced the response |
| `X-Upstream-Model` | `gpt-4o-mini` | Same |
| `X-Token-Usage` | `prompt=13;completion=20;total=33;source=provider` | JSON responses up to 256 KiB. **Never on streams.** |
| `X-Gateway-Attempts` | `2` | From Phase 2 |
| `X-Cache-Status` | `MISS` | `BYPASS` until Phase 4, then `HIT`, `MISS`, `SEMANTIC_HIT` or `BYPASS` |
| `X-Gateway-Downgraded-From` | `tier-smart` | From Phase 3, only after a downgrade |
| `Retry-After` | `12` | On 429, and on 503 where a wait is known. Whole seconds. |

`X-Token-Usage` cannot exist on a stream. Headers are sent at the commit point, before the output is generated. Streaming clients that need totals set `stream_options.include_usage`. HTTP trailers were rejected because many clients and proxies drop them.

A client may send `X-Client-Request-Id`, up to 128 printable ASCII characters. It is logged and never trusted as an identifier.

### `POST /v1/chat/completions`: request schema

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "ChatCompletionRequest",
  "type": "object",
  "required": ["model", "messages"],
  "properties": {
    "model": { "type": "string", "minLength": 1, "maxLength": 128 },
    "messages": {
      "type": "array",
      "minItems": 1,
      "items": {
        "type": "object",
        "required": ["role"],
        "properties": {
          "role": { "type": "string" },
          "content": { "type": ["string", "array", "null"] }
        },
        "additionalProperties": true
      }
    },
    "stream": { "type": ["boolean", "null"], "default": false },
    "stream_options": {
      "type": ["object", "null"],
      "properties": { "include_usage": { "type": "boolean" } },
      "additionalProperties": true
    }
  },
  "additionalProperties": true
}
```

`additionalProperties` is `true` on purpose. Fields such as `temperature`, `tools` and `response_format` pass through, and the provider validates them.

### Response schema (JSON)

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "ChatCompletionResponse",
  "type": "object",
  "required": ["id", "object", "created", "model", "choices"],
  "properties": {
    "id": { "type": "string" },
    "object": { "const": "chat.completion" },
    "created": { "type": "integer" },
    "model": { "type": "string" },
    "choices": {
      "type": "array",
      "items": {
        "type": "object",
        "required": ["index", "message", "finish_reason"],
        "properties": {
          "index": { "type": "integer" },
          "message": { "type": "object" },
          "finish_reason": { "type": ["string", "null"] }
        },
        "additionalProperties": true
      }
    },
    "usage": {
      "type": "object",
      "required": ["prompt_tokens", "completion_tokens", "total_tokens"],
      "properties": {
        "prompt_tokens": { "type": "integer", "minimum": 0 },
        "completion_tokens": { "type": "integer", "minimum": 0 },
        "total_tokens": { "type": "integer", "minimum": 0 }
      },
      "additionalProperties": true
    }
  },
  "additionalProperties": true
}
```

### Stream event schema (SSE)

Each `data:` line holds one object of this shape, or the literal `[DONE]`.

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "ChatCompletionChunk",
  "type": "object",
  "required": ["id", "object", "created", "model", "choices"],
  "properties": {
    "id": { "type": "string" },
    "object": { "const": "chat.completion.chunk" },
    "created": { "type": "integer" },
    "model": { "type": "string" },
    "choices": {
      "type": "array",
      "description": "Empty on the final usage event",
      "items": {
        "type": "object",
        "required": ["index", "delta"],
        "properties": {
          "index": { "type": "integer" },
          "delta": { "type": "object" },
          "finish_reason": { "type": ["string", "null"] }
        },
        "additionalProperties": true
      }
    },
    "usage": { "type": ["object", "null"] }
  },
  "additionalProperties": true
}
```

A stream that fails after commit looks like this. There is no `[DONE]` line.

```text
data: {"id":"chatcmpl-1","object":"chat.completion.chunk","created":1767151440,"model":"gpt-4o-mini","choices":[{"index":0,"delta":{"content":"Hello"},"finish_reason":null}]}

data: {"error":{"message":"The upstream closed the stream early.","type":"upstream_error","param":null,"code":"upstream_truncated","request_id":"req_01JH2V7Q"}}

```

### Error schema

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "GatewayError",
  "type": "object",
  "required": ["error"],
  "properties": {
    "error": {
      "type": "object",
      "required": ["message", "type", "param", "code", "request_id"],
      "properties": {
        "message": { "type": "string" },
        "type": {
          "enum": ["invalid_request_error", "authentication_error", "permission_error",
                   "rate_limit_error", "upstream_error", "gateway_error"]
        },
        "param": { "type": ["string", "null"] },
        "code": { "type": "string" },
        "request_id": { "type": "string" }
      }
    }
  }
}
```

### Status and error codes

| Status | `code` | Should the client retry? |
| --- | --- | --- |
| 400 | `invalid_json`, `invalid_request`, `unsupported_feature` | No, fix the request |
| 401 | `invalid_api_key` | No |
| 403 | `model_not_allowed` | No, ask for access |
| 404 | `model_not_found` | No. The key allows the model, but it no longer exists. |
| 413 | `request_too_large` | No |
| 429 | `upstream_rate_limited`, `rate_limit_exceeded` | Yes, after `Retry-After` |
| 429 | `budget_exhausted` | Not until the window frees budget |
| 500 | `internal_error` | Yes, once |
| 502 | `upstream_error`, `upstream_truncated`, `upstream_malformed_event`, `upstream_malformed_response` | Yes, with backoff |
| 502 | `upstream_auth_failed`, `upstream_quota_exhausted` | No, the platform team is alerted |
| 503 | `gateway_overloaded`, `no_healthy_upstream`, `auth_unavailable` | Yes, after `Retry-After` or with backoff |
| 504 | `upstream_timeout` | Yes, with backoff |

### `POST /admin/v1/virtual-keys`

Request schema:

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "CreateVirtualKeyRequest",
  "type": "object",
  "required": ["name", "team_id", "environment", "allowed_models"],
  "properties": {
    "name": { "type": "string", "minLength": 3, "maxLength": 64 },
    "team_id": { "type": "string", "pattern": "^[a-z0-9-]{2,32}$" },
    "environment": { "enum": ["live", "test"] },
    "allowed_models": {
      "type": "array",
      "minItems": 1,
      "maxItems": 50,
      "uniqueItems": true,
      "items": { "type": "string" }
    },
    "expires_at": { "type": ["string", "null"], "format": "date-time" }
  },
  "additionalProperties": false
}
```

Response 201. This is the only time `key` is returned. Send `Cache-Control: no-store`.

```json
{
  "key_id": "8fK2mQ9xLr4T",
  "key": "gwk_live_8fK2mQ9xLr4T_<43-character secret>",
  "name": "search-backend",
  "team_id": "search",
  "environment": "live",
  "allowed_models": ["gpt-4o-mini"],
  "status": "active",
  "created_at": "2026-12-31T03:24:00Z",
  "expires_at": null
}
```

Errors: 401 for a bad admin credential, 409 `name_conflict` for a duplicate name in the team, 422 `validation_failed` for an unknown field, unknown model or past expiry. Revoking an already revoked key returns 204.

### `PUT /admin/v1/routes/{alias}`

Send `If-None-Match: *` to create, or `If-Match: "<version>"` to replace.

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "RoutePolicy",
  "type": "object",
  "required": ["targets"],
  "properties": {
    "description": { "type": "string", "maxLength": 256 },
    "targets": {
      "type": "array",
      "minItems": 1,
      "maxItems": 5,
      "uniqueItems": true,
      "items": {
        "type": "object",
        "required": ["provider", "model"],
        "properties": {
          "provider": { "enum": ["openai", "gemini", "mock"] },
          "model": { "type": "string" }
        },
        "additionalProperties": false
      }
    },
    "max_attempts": { "type": "integer", "minimum": 1, "maximum": 3, "default": 3 },
    "timeouts_ms": {
      "type": "object",
      "properties": {
        "first_event": { "type": "integer", "minimum": 1000, "maximum": 120000 },
        "idle": { "type": "integer", "minimum": 1000, "maximum": 60000 },
        "pre_commit_deadline": { "type": "integer", "minimum": 1000, "maximum": 180000, "default": 45000 },
        "total": { "type": "integer", "minimum": 1000, "maximum": 600000 }
      },
      "additionalProperties": false
    }
  },
  "additionalProperties": false
}
```

The response returns the stored policy with `alias`, `version`, `updated_by` and `updated_at`, and an `ETag` equal to the version.

Errors: 412 `version_conflict` for a stale version, 428 `precondition_required` for a missing precondition, 422 `invalid_route` for an unknown model, a mock target in production, an alias named like a model, or `first_event` above `pre_commit_deadline`.

## 6. Phase 1 sprint backlog

Eight tickets, done in order. Each one ends with something you can run and show. Points are relative size, not days.

| Ticket | Delivers | Covers | Points |
| --- | --- | --- | --- |
| TICKET-01 | Bare JSON pass-through | FR-102 (part) | 3 |
| TICKET-02 | Scriptable fake upstream and test harness | Test base for all FRs | 3 |
| TICKET-03 | Validation, errors and timeouts | FR-106, FR-102 | 5 |
| TICKET-04 | Virtual keys and admin endpoints | FR-103 | 5 |
| TICKET-05 | SSE relay, happy path | FR-101 (part) | 5 |
| TICKET-06 | Stream failures, cancellation and load test | FR-101 (rest), NFR | 8 |
| TICKET-07 | TTFT, completion record and metrics | FR-104, observability | 5 |
| TICKET-08 | Token metering and Phase 1 exit gate | FR-105 | 8 |

**Applies to every ticket:** automated tests pass in CI, no secret or prompt text appears in logs, the README is current, and design decisions are recorded in a short decision note.

### TICKET-01: Bare HTTP pass-through proxy

**Goal:** a request sent to the gateway returns the upstream’s JSON answer.

**Scope:** `POST /v1/chat/completions` for JSON only, one configured upstream and provider key, a generated `X-Gateway-Request-Id`, liveness and readiness endpoints, structured JSON logs.

**Out of scope:** client authentication, streaming, retries. Do not expose this version outside your machine.

**Definition of Done**

- [ ] An official OpenAI SDK gets a completion after changing only its base URL
- [ ] Unknown request and response fields survive the round trip, proven by a test
- [ ] The provider key comes from the environment, and startup fails with a clear message if it is missing
- [ ] Client `Authorization` and hop-by-hop headers are not forwarded
- [ ] The request ID is in the response header and in every log line for that request
- [ ] `stream: true` returns 400 `unsupported_feature` for now

### TICKET-02: Scriptable fake upstream and test harness

**Goal:** reproduce any upstream failure on demand, without network access or cost.

**Scope:** a separate process that speaks the OpenAI format, with the scenarios listed in FR-206. It records every request it receives and whether its connection was closed early.

**Depends on:** TICKET-01

**Definition of Done**

- [ ] All nine FR-206 scenarios work for streaming, and the relevant ones for JSON
- [ ] Tests can ask how many requests arrived, with which headers, and whether the client cancelled
- [ ] It can split output at any byte, including inside a UTF-8 character
- [ ] It sustains 500 streams at 20 events per second on its own
- [ ] TICKET-01 tests run against it, and CI needs no provider key

### TICKET-03: Validation, error format and timeouts

**Goal:** every failure returns the documented error, at the documented time.

**Scope:** 2 MiB body limit, field validation, the full mapping of upstream failures, connect and total timeouts for JSON, the 256 KiB response buffer.

**Depends on:** TICKET-02

**Definition of Done**

- [ ] All FR-106 and FR-102 scenarios pass, except the streaming timeout and token header cases
- [ ] One table-driven test covers every Phase 1 row of the error code table that JSON requests can reach
- [ ] An upstream 401 becomes 502, and no upstream error text leaks
- [ ] A 3 MiB body without `Content-Length` is stopped at 2 MiB
- [ ] Unexpected internal errors return 500 with a request ID and no stack trace

### TICKET-04: Virtual key authentication and admin endpoints

**Goal:** only valid, permitted keys reach the upstream, and a leaked key can be killed in 30 s.

**Scope:** key table with migrations, create, list and revoke endpoints on a separate port, authentication on the public endpoint, a 30 s cache, model permission.

**Depends on:** TICKET-03

**Definition of Done**

- [ ] All FR-103 scenarios pass (completion record checks move to TICKET-07)
- [ ] The database holds no value from which a usable key can be recovered
- [ ] Two running instances both reject a revoked key within 30 s
- [ ] With the database stopped, cached keys work and uncached keys get 503
- [ ] A malformed key causes no database query
- [ ] A test scans all captured logs for the full key and finds nothing

### TICKET-05: SSE relay, happy path

**Goal:** a streaming client sees tokens as they are produced.

**Scope:** SSE event parsing, the commit point, flush per event, response headers, `[DONE]`, the first-event timeout.

**Depends on:** TICKET-04

**Definition of Done**

- [ ] The FR-101 “relayed as they arrive” and “split across reads” scenarios pass
- [ ] A test proves events are not batched: event 1 arrives before the upstream sends event 2
- [ ] Parser tests cover LF and CRLF line endings, comments, multi-line data, several events per read and one event over many reads
- [ ] An upstream failure before the first event returns a real 4xx or 5xx
- [ ] An official OpenAI SDK can iterate over a stream from start to finish

### TICKET-06: Stream failures, cancellation and load test

**Goal:** a broken stream is clean, cheap and bounded, at 500 streams.

**Scope:** in-band error events, client disconnect, upstream cancellation, idle and total timeouts, keep-alive comments, slow clients, the in-flight limit, graceful shutdown.

**Depends on:** TICKET-05

**Definition of Done**

- [ ] All FR-101 scenarios pass, and each edge case has its own test (completion record checks move to TICKET-07)
- [ ] The fake upstream confirms cancellation within 1 s after a disconnect is detected
- [ ] 500 streams run for 30 minutes, with heap growth after GC below 5% and fewer than 100 platform threads
- [ ] The JFR recording shows no pinning above 20 ms, or a decision note explains the source and the fix
- [ ] 50 clients that never read do not slow the other 450
- [ ] Request 601 gets 503 with `Retry-After`
- [ ] A restart under load cuts no stream that would finish within 300 s

### TICKET-07: TTFT, completion record and metrics

**Goal:** every request explains itself through one log line, and latency can be graphed.

**Scope:** timing fields, outcome classification, the exactly-once `request.completed` record, the Phase 1 metrics, trace propagation, a basic dashboard.

**Depends on:** TICKET-06

**Definition of Done**

- [ ] All FR-104 scenarios pass, plus the completion record checks from FR-101 and FR-103
- [ ] Every outcome value is produced by at least one test
- [ ] The race test (disconnect and upstream failure together, 1,000 runs) gives exactly 1,000 records
- [ ] The record is validated against a versioned schema in CI
- [ ] The dashboard shows request rate, outcomes, TTFT p50, p95 and p99, overhead and active streams
- [ ] Overhead at reference load meets the section 4 targets, or the gap is recorded with its cause

### TICKET-08: Token metering and Phase 1 exit gate

**Goal:** every request has a token count with a known source, and Phase 1 is ready to build on.

**Scope:** usage injection and removal, reading usage from JSON and SSE, incremental estimation, `X-Token-Usage`, token metrics.

**Depends on:** TICKET-07

**Definition of Done**

- [ ] All FR-105 scenarios pass, and `X-Token-Usage` works for JSON
- [ ] Clients that did not ask for usage never see the extra event
- [ ] Estimates are within 5% of the reference tokenizer on English, Vietnamese, source code and emoji samples
- [ ] A 10 MiB stream retains no more than 64 KiB
- [ ] For 20 real provider calls, recorded tokens equal the provider’s numbers exactly
- [ ] The TICKET-06 load test passes again with metering on
- [ ] Every FR-101 to FR-106 scenario is automated and linked to its requirement ID

## 7. Production platform track

This track turns the gateway into a distributed system that runs on AWS. It covers database tuning, event streaming, service boundaries, cloud infrastructure and Kubernetes. Each technology is here because the gateway has a problem that needs it.

![Diagram: Only Redis sits on the request path; Kafka decouples the rest (target architecture · 3 services, Redis, Kafka, PostgreSQL on AWS)](images/chart-d7375d477c656696.png)

+ Client apps · virtual key
+ AWS ALB · TLS, routing
+ Gateway pods (highlighted) · proxy, route, meter
+ Providers · OpenAI, Gemini
+ Control plane · keys, routes, OIDC
+ Redis (ElastiCache) · live budget counters
+ Kafka · usage, config events
+ PostgreSQL (RDS) · partitioned ledger
+ Ledger service · idempotent consumer
+ Client apps → AWS ALB
+ AWS ALB → Gateway pods
+ Gateway pods → Providers
+ Gateway pods → Redis (ElastiCache)
+ Gateway pods → Kafka: usage events
+ Control plane ⇢ Gateway pods: config events via Kafka
+ Kafka → Ledger service
+ Ledger service → PostgreSQL (RDS)
+ Control plane → PostgreSQL (RDS)
+ PostgreSQL (RDS) ⇢ Redis (ElastiCache): reconcile hourly

| ID | Requirement | Problem it solves | Lands in |
| --- | --- | --- | --- |
| IR-501 | Ledger storage and query performance | Finance needs a team’s monthly cost in milliseconds, over tens of millions of rows | Phase 3 |
| IR-502 | Kafka event pipeline | Usage must be recorded without slowing or losing a response | Phase 3 |
| IR-503 | Service split and budget consistency | Budgets are shared by many instances, any of which can die | Phase 3 |
| IR-504 | AWS infrastructure as code | The system must be rebuilt from nothing, and torn down to save money | Phase 5 |
| IR-505 | Kubernetes for long-lived streams | A normal rolling update would cut answers in half | Phase 5 |
| IR-506 | Observability and failure drills | Resilience is a claim until someone breaks the system on purpose | Phase 5 |
| IR-507 | OAuth2 and OIDC for admins | A shared admin password has no owner and no roles | Phase 3 |

### IR-501: Ledger storage and query performance

**User story:** As an Engineering Manager, I want cost by team, key and model for any month in under a second, so that I can act on spend while it is happening.

**Detailed behaviour**

1. Store one row per upstream attempt in a table partitioned by month on `occurred_at`. Store money as whole micro-dollars.
2. Make writes idempotent with a unique key on request ID, attempt number and `occurred_at`. PostgreSQL requires the partition column in that key.
3. Keep an hourly rollup per team, key and model. Update it in the same transaction as the raw row, and only if that row was new.
4. Dashboards read the rollup. Only the request detail page reads raw rows.
5. Page through raw rows by the last seen time and ID, never by offset.
6. Detach partitions older than 13 months and archive them to S3.
7. Every index has a written reason: the query it serves, and its plan before and after.

**Performance targets**, on 20 million generated rows and the same hardware before and after:

| Query or operation | Target |
| --- | --- |
| Month-to-date cost for one team | p95 under 100 ms |
| One page of 50 raw requests, at any depth | p95 under 50 ms |
| Sustained writes, batched | 2,000 rows per second |
| Adding an index | No blocked writes |

**Edge cases and failure scenarios**

| Case | Required behaviour |
| --- | --- |
| The same event arrives twice, just before and after midnight on the 1st | `occurred_at` comes from the event, never from insert time. Otherwise the copy lands in another partition and is counted twice. |
| Next month’s partition does not exist | Create partitions 3 months ahead. Alert if fewer than 2 remain. |
| One team produces 80% of all rows | Test plans with skewed data. An index that helps a small team may be ignored for a large one. |
| An index is needed on the partitioned table in production | PostgreSQL cannot build it concurrently on the parent. Build it per partition, then attach. |
| Reports read from a replica that lags | Show the time of the data. Never use a replica for budget decisions. |
| A column is renamed while old and new versions run together | Add, backfill, switch, then remove, over separate releases. |

**Acceptance criteria**

```gherkin
Feature: IR-501 Ledger storage

  Scenario: Duplicate event
    Given an event for request "req_1" attempt 1 is already stored
    When the same event is consumed again
    Then the ledger still has one row for it
    And the hourly rollup is unchanged

  Scenario: Only the needed partitions are read
    Given the ledger holds 13 months and 20 million rows
    When a manager opens the current month for one team
    Then the query plan touches only the current month
    And p95 over 1000 runs is under 100 ms

  Scenario: Deep paging
    Given a team has 1 million requests
    When a user opens page 10000
    Then the response time is within 20% of page 1
```

### IR-502: Kafka event pipeline

**User story:** As an Engineering Manager, I want every finished request to reach the ledger even when parts of the system fail, so that I can trust the totals.

**Detailed behaviour**

1. The gateway publishes `usage.completed.v1` after each request. The client never waits for it.
2. The producer is idempotent and waits for all in-sync replicas. If Kafka is down, events go to a bounded local disk buffer and are replayed later.
3. Use the request ID as the message key. Ordering is not needed, because ledger writes are idempotent and totals can be added in any order.
4. The consumer commits its offset only after the database transaction commits.
5. Retry a failing event 3 times with backoff, then send it to a dead-letter topic with the reason. One bad event must not block a partition.
6. The control plane writes a key or route change and an outbox row in one transaction. A relay publishes `config.changed.v1` from the outbox.
7. Schemas may only change in backward-compatible ways. CI checks this.
8. 95% of events are visible in the ledger within 30 s.

**Edge cases and failure scenarios**

| Case | Required behaviour |
| --- | --- |
| Consumer dies after the database commit, before the offset commit | The event is delivered again and ignored as a duplicate. |
| All gateway instances share one consumer group for config events | Wrong design: only one instance would see each revocation. Every instance must read every config event. |
| Consumer batch takes longer than the poll limit | Kafka reassigns its partitions and work is repeated. Keep batches small and alert on rebalances. |
| Pod is killed while its disk buffer holds events | The buffer must survive a container restart. A lost node can lose it, so state that limit and measure it. |
| PostgreSQL is down for 20 minutes | Pause consumption. Do not fill the dead-letter topic with healthy events. |

**Acceptance criteria**

```gherkin
Feature: IR-502 Event pipeline

  Scenario: Kafka outage
    Given Kafka is stopped for 5 minutes under a load of 50 requests per second
    When Kafka starts again
    Then no client request failed because of the outage
    And within 5 minutes the ledger has exactly one row per attempt

  Scenario: Poison message
    Given one event cannot be parsed
    When the consumer reaches it
    Then it is in the dead-letter topic after 3 retries
    And the events behind it are processed

  Scenario: Outbox survives a crash
    Given the control plane crashes after revoking a key and before publishing
    When it restarts
    Then the change is published
    And every gateway instance rejects the key
```

### IR-503: Service split and budget consistency

**User story:** As a Platform Engineer, I want the request path to depend on as little as possible, so that an admin or reporting failure never stops AI features.

**Detailed behaviour**

1. Run three services: **gateway** (request path), **control plane** (keys, routes, prices, budgets) and **ledger** (storage and reports). Each owns its tables, and none reads another’s.
2. The gateway keeps serving when the control plane, Kafka or the ledger is down.
3. Redis holds live budget counters. The ledger is the durable truth. Redis is a fast copy that can be rebuilt.
4. A budget goes through reserve, settle or release. Release is the compensating step when a request fails.
5. An hourly job compares Redis with the ledger, corrects differences, and alerts above 1%.
6. Only one instance runs that job, using a lease with a fencing number that grows each time.

**Edge cases and failure scenarios**

| Case | Required behaviour |
| --- | --- |
| Redis fails over and loses its last writes | Counters are too low, so teams could overspend. Rebuild from the ledger at once and record the gap. |
| The job’s instance pauses for 60 s and its lease expires | A second instance takes over. Writes with the older fencing number are refused. |
| Two instances have clocks 5 s apart | Use the Redis server’s time for windows, never the instance’s. |
| Settle arrives after the reservation expired | Apply the actual cost anyway. The money was spent. |
| Redis is unreachable | Follow the decision listed below: allow requests under a small local limit. Raise an alert. |

**Acceptance criteria**

```gherkin
Feature: IR-503 Budget consistency

  Scenario: Parallel spend
    Given a budget with room for exactly 10 requests
    When 200 requests arrive in parallel across 3 instances
    Then exactly 10 are accepted and 190 receive HTTP 429

  Scenario: Supporting services are down
    Given the control plane, Kafka and the ledger service are stopped
    When a client with a cached key sends requests for 5 minutes
    Then all valid requests succeed

  Scenario: Redis loses data
    Given Redis restarts empty
    When the rebuild finishes
    Then every counter is within 1% of the ledger
```

### IR-504: AWS infrastructure as code

**User story:** As a Platform Engineer, I want one command to build the whole environment and one to remove it, so that nobody has to remember what was clicked.

**Detailed behaviour**

1. Describe everything in Terraform. Nothing is created by hand in the console.
2. Use one VPC over 2 availability zones. Only the load balancer is public. Database, cache and pods are in private subnets.
3. Use RDS for PostgreSQL, ElastiCache for Redis, S3 for the archive, Secrets Manager for provider keys, ECR for images and CloudWatch for alarms.
4. GitHub Actions gets short-lived AWS access through OIDC. No AWS key is stored in GitHub.
5. Each service has its own IAM role with only the permissions it uses.
6. Tag every resource with project, environment and owner. Set a budget alarm before creating anything else.
7. Write a one-page cost note: monthly estimate, the three biggest items, and what was done to reduce them.

**Edge cases and failure scenarios**

| Case | Required behaviour |
| --- | --- |
| The load balancer closes idle connections after 60 s by default | A 90 s JSON request would fail. Set the idle timeout above the 120 s request limit. |
| Two pipeline runs apply Terraform at the same time | Keep state in S3 with locking. The second run waits or fails. |
| RDS fails over to its standby | Open connections die. The pool must recover without a restart, in under 2 minutes. |
| A provider key is rotated | Pods use the new key without a redeploy. |
| Destroy leaves disks, load balancers or snapshots behind | Check by tag after each destroy. Forgotten resources are the usual surprise on a bill. |

**Acceptance criteria**

```gherkin
Feature: IR-504 Infrastructure as code

  Scenario: Rebuild from nothing
    Given an AWS account with no project resources
    When the pipeline applies the configuration
    Then a streaming completion succeeds through the public address
    And a second plan shows no changes

  Scenario: The database is private
    Given the environment is running
    When a connection to the database is tried from the internet
    Then the connection fails

  Scenario: Clean removal
    Given the environment is running
    When destroy completes
    Then a search by project tag returns only the state bucket
```

### IR-505: Kubernetes for long-lived streams

**User story:** As an Internal App Developer, I want deploys to be invisible, so that my users never lose half an answer.

**Detailed behaviour**

1. Package each service as a Helm chart. Run the same charts on a local cluster every day, and on EKS for demos and tests.
2. Readiness means “able to take new requests”. Liveness means “the process is stuck”. Liveness never checks a database, cache or provider.
3. On shutdown, stop being ready, wait for the load balancer to notice, then let streams finish for up to 300 s. The pod’s grace period and the load balancer’s drain time must both be longer than that.
4. Scale on active streams per pod. CPU is a poor signal, because a waiting stream uses almost none.
5. Update one pod at a time with no loss of capacity, and spread pods over both zones.
6. Set memory requests and limits, and size the Java heap as a share of the container limit.

**Edge cases and failure scenarios**

| Case | Required behaviour |
| --- | --- |
| Redis is down and liveness checks Redis | Every pod restarts in a loop and a small fault becomes an outage. A test must prove this cannot happen. |
| Scale-in picks a pod with 200 running streams | The pod drains first. Scale in slowly, after 5 quiet minutes. |
| New pods get no traffic, because old streams stay on old pods | Expected with long connections. Balance by outstanding requests, not round robin. |
| The container is killed for memory while the heap looks healthy | Off-heap buffers and threads also count. Track container memory, not only heap. |

**Acceptance criteria**

```gherkin
Feature: IR-505 Streaming-safe operations

  Scenario: Rolling update under load
    Given 300 streams of 60 seconds each are running on 3 pods
    When a new version is rolled out
    Then no stream ends with an outcome other than "completed"

  Scenario: Scale out on streams
    Given the target is 200 active streams per pod and 2 pods are running
    When active streams rise to 900
    Then at least 5 pods are ready within 3 minutes

  Scenario: Dependency failure does not restart pods
    Given Redis and PostgreSQL are unreachable
    When 5 minutes pass
    Then no gateway pod has restarted
```

### IR-506: Observability and failure drills

**User story:** As a Platform Engineer, I want proof that the system survives failures, so that I find the weak points before users do.

**Detailed behaviour**

1. Send traces, metrics and logs through OpenTelemetry to Prometheus, Grafana and a log store. One request ID must lead from a log line to its trace.
2. Pass trace context through Kafka headers, so that a trace covers the gateway and the ledger.
3. Build three dashboards: service health against SLOs, cost by team, and pipeline health (consumer lag, dead letters, rollup delay).
4. Every alert links to a runbook with the first three things to check.
5. Run five drills under load: kill a pod, stop Redis, stop Kafka, fail over the database, and make a provider hang.
6. Write one page per drill: what was expected, what happened, what was changed.

**Edge cases and failure scenarios**

| Case | Required behaviour |
| --- | --- |
| Tracing every request costs more than the service | Sample 5% of normal requests and keep all errors and slow requests. |
| The telemetry collector is down | Requests are unaffected. Drop telemetry, never block. |
| An alert fires but no user was affected | Remove it or tie it to an SLO. |

**Acceptance criteria**

```gherkin
Feature: IR-506 Failure drills

  Scenario: Pod loss
    Given 3 gateway pods carry the reference load
    When one pod is killed without warning
    Then only streams on that pod fail
    And new requests succeed at 99.9% or more during the next 5 minutes

  Scenario: From alert to cause
    Given the ledger database is stopped
    When consumer lag passes its threshold
    Then an alert fires within 5 minutes with a runbook link
    And the trace of a delayed event shows the failing database call
```

### IR-507: OAuth2 and OIDC for the admin API

**User story:** As a Platform Engineer, I want admins to sign in with their own identity and role, so that every change has a name on it.

**Detailed behaviour**

1. The control plane accepts access tokens from an OIDC provider. Use Keycloak in development.
2. Validate signature, issuer, audience and expiry. Fetch signing keys from the provider and cache them.
3. Roles: `platform-admin` changes everything, `team-owner` manages keys of its own team, `finops-viewer` reads costs only.
4. Virtual keys stay as they are for apps. OIDC is for people.

**Edge cases and failure scenarios**

| Case | Required behaviour |
| --- | --- |
| The provider rotates its signing key | Refresh the key set once on an unknown key ID, with a rate limit. |
| A valid token was issued for another application | Reject it on audience. |
| A team owner puts another team’s ID in the request | Return 403. Take the team from the token, never from the body alone. |

**Acceptance criteria**

```gherkin
Feature: IR-507 Admin authorisation

  Scenario: Cross-team access
    Given a user with role "team-owner" for team "search"
    When the user creates a key for team "payments"
    Then the response is HTTP 403
    And the attempt is in the audit log

  Scenario: Wrong audience
    Given a valid token issued for another application
    When it is sent to the admin API
    Then the response is HTTP 401
```

### Platform backlog

INF-01 can start as soon as Phase 1 passes its gate. INF-02 to INF-05 deliver Phase 3, together with FR-301 to FR-304. They need only Phase 1, except the 85% downgrade in FR-302, which needs Phase 2 aliases. INF-06 to INF-08 are Phase 5. Phase 4 can wait until after them.

| Ticket | Delivers | Covers | Points | Evidence to keep |
| --- | --- | --- | --- | --- |
| INF-01 | Container image, CI pipeline, Helm chart on a local cluster | IR-505 (part) | 5 | Pipeline run, image size |
| INF-02 | Partitioned ledger, 20 million rows, tuning report | IR-501 | 8 | Query plans before and after |
| INF-03 | Kafka usage pipeline with dead letters and disk buffer | IR-502 | 8 | Kafka outage test result |
| INF-04 | Control plane as a service, outbox, OIDC | IR-502, IR-503, IR-507 | 8 | Two-instance revocation test |
| INF-05 | Budget reserve and settle, reconciliation job | IR-503, FR-301 | 8 | 200 parallel requests test |
| INF-06 | Terraform base: network, RDS, cache, secrets, OIDC for CI | IR-504 | 8 | Apply and destroy logs, cost note |
| INF-07 | EKS deployment, autoscaling, streaming-safe rollout | IR-505 | 8 | Rollout under load, scaling graph |
| INF-08 | OpenTelemetry, dashboards, five failure drills | IR-506 | 8 | Dashboards, drill reports |

**Definition of Done**

- [ ] INF-01: every merge to main builds, tests, scans and publishes an image, and one command installs it on a local cluster
- [ ] INF-02: all four performance targets are met, and the report shows at least three queries with their plans before and after
- [ ] INF-03: all IR-502 pipeline scenarios pass, and producer, broker and consumer are each killed once under load without losing an event
- [ ] INF-04: all IR-507 scenarios and the outbox scenario pass, and the gateway runs with the control plane stopped
- [ ] INF-05: all IR-503 scenarios pass on 3 instances, repeated 20 times without a failure
- [ ] INF-06: all IR-504 scenarios pass, the budget alarm was tested, and no long-lived AWS key exists
- [ ] INF-07: all IR-505 scenarios pass on EKS, and the environment is destroyed afterwards
- [ ] INF-08: all five drill reports are in the repository, and each led to a fix or a stated reason for none

### Keeping AWS affordable

New AWS accounts get [up to $200 in credits](https://aws.amazon.com/free/), and the free plan ends after 6 months or when the credits run out. Some services are [not available on the free plan](https://aws.amazon.com/blogs/aws/aws-free-tier-update-new-customers-can-get-started-and-explore-aws-with-up-to-200-in-credits), so check EKS before planning around it.

- Work on the local cluster every day. Create AWS only for INF-06 to INF-08, then destroy it the same day.
- The items that cost money while idle are the EKS control plane, NAT gateways, the load balancer, RDS and ElastiCache.
- Run Kafka inside the cluster. Record in a decision note why a managed service (MSK) would be chosen in a real company.
- Open the AWS account only when INF-06 starts. The 6 months begin on that day.

## Decisions to confirm

Each has a working default, so none blocks TICKET-01.

| Decision | Default in this document | The other choice | Decide by |
| --- | --- | --- | --- |
| Concurrency model | Blocking style on virtual threads. Simpler code and stack traces, natural backpressure, but pinning must be checked on Java 21. | Reactive (WebFlux). No pinning concern, but harder to debug and learn. | TICKET-05 |
| Commit point | First valid event, even if it has only a role | First event with text. Allows fallback a little later, but delays headers and holds events back. | FR-203 |
| Malformed event after commit | Stop with an error | Skip it and continue. More forgiving, but answers can lose text unnoticed. | TICKET-06 |
| Budget store is down | Allow requests under a small local limit | Block all requests. Safer for cost, but Redis becomes a single point of failure. | FR-301 |

## Sources

The latency, limit and threshold numbers in this document are engineering targets chosen for this project, not published benchmarks. Provider and JDK behaviour was checked against:

- [OpenAI SDK reference: `include_usage`](https://rubydoc.info/github/openai/openai-ruby/OpenAI/Models/Chat/ChatCompletionStreamOptions), including that an interrupted stream may never deliver usage
- [Gemini API: generating content](https://ai.google.dev/api/generate-content), for usage fields and blocked prompts
- [JEP 491: Synchronize Virtual Threads without Pinning](https://openjdk.org/jeps/491)
- [JDK 24 feature list](https://openjdk.org/projects/jdk/24/)
