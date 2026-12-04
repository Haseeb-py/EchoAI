# Module 6 escalation rules

The shared `app.services.escalation` evaluator applies the following rules in order (`module-6-escalation-v1`) to every finalized customer turn, whether it arrived through the text API or the LiveKit worker callback.

1. An explicit human/supervisor request (`human`, `supervisor`, `real person`, or `agent please`) creates a high alert.
2. Critical-risk language (`cancel`, `complaint`, `legal action`, or `fraud`) creates a high alert.
3. An opt-out/refusal creates a high alert, so that no-contact handling is reviewable.
4. An `angry` emotion or sentiment score at or below `-0.65` creates a high alert.
5. The second unresolved objection in the same call creates a high alert.

The first matching rule wins. A repeated callback does not duplicate an open alert with the same call and reason; it returns that persisted alert. Each newly created alert has an `auto_triggered` audit event containing the rule version and rule identifier.

## Live takeover contract

Alerts do not automatically transfer audio. A supervisor or administrator must explicitly choose **Takeover** on an active LiveKit call. That makes a 90-second reservation and records an audit event. The requesting supervisor must choose **Join takeover**, connect to the room, and prepare their microphone. The worker checks that the supervisor has actually joined, pauses AI replies, and confirms the handoff before the database records ownership. The agent browser then disables its microphone and disconnects its room transport.

The agent's Voice Lab shows the threshold alert, acknowledgement, pending supervisor join, and the confirmed supervisor's name without a refresh. The worker also disconnects the former agent from the LiveKit room before confirming the handoff. EchoAI will not issue that agent another join token for the transferred call. The initial agent token lasts 60 seconds. [Self-hosted LiveKit does not revoke already-issued tokens on removal](https://docs.livekit.io/frontends/reference/tokens-grants/), and the room server may refresh tokens with a longer expiry. Server-side removal is therefore not a guarantee of immediate revocation of a copied token.

If the worker cannot confirm that it paused AI output, takeover fails without recording ownership. Resolving an alert documents the outcome but does not silently resume the AI; a human takeover remains explicit for the rest of the live call.

The separate customer audio participant uses the identity `echoai-customer-<call_id>` in the call's existing LiveKit room. A trusted LiveKit bridge issues this participant's room-scoped token. The worker continues transcribing that participant after transfer, and the supervisor hears the participant directly over LiveKit. The agent browser's microphone can simulate customer input before takeover. A separate customer leg is required to exercise a two-party handoff.

Private coaching messages are available through the assigned agent's authenticated UI and endpoint. The worker, AI prompts, and LiveKit audio and data channels do not carry these messages.

## Run the two tabs locally

On the regular launcher, keep your agent tab at `http://127.0.0.1:3000/login` and open the supervisor tab at `http://localhost:3000/login`. These hostnames keep their login cookies separate even in the same browser profile. For a single hostname, use separate browser profiles instead. Start a call and click **Connect audio** as the agent. In the supervisor tab, open **Escalations** or **Live Activity**, then the matching call's monitor. Use **Takeover** and **Join takeover** to accept it. A separate test customer must remain in the same room to hear the supervisor after the original agent disconnects.
