# Twiggy MCP | OAuth 2.1 design

**Current boundary.** The [MCP endpoint](../backend/mcp_server.py) accepts evaluator bearers and issuer-signed OAuth tokens with the right audience and scopes. [Sign-in and grants](../backend/oauth.py) pass against a local provider. A real Auth0 tenant remains untested.

[Architecture](../ARCHITECTURE.md) · [Streaming app](GENIE_STREAMING.md) · [Implementation plan](superpowers/plans/2026-12-22-twiggy-genie.md)

**Decided:** Auth0 for sign-in and OAuth 2.1, Supabase Postgres for application data. Pre-register Genie and Inspector for the first release. Provider configuration and live interoperability remain untested. **Update 2026-12-27:** diners now sign up and log in with email and password through Supabase Auth ([routes](../backend/supabase_auth.py)). The server makes their built-in Genie's MCP credential itself. Auth0 applies only to OAuth from outside MCP clients.

**Assessment interpretation.** POST /api/eval/token provisions a new user with the submitted diet, allergens, city and budget and returns {"token":"..."}. The caller sends Authorization: Bearer <token> directly to /mcp. No redirect, callback, client ID or registration request is required. Repeating the same profile creates a different principal with an empty cart. OAuth dynamic registration creates an application identity, which the grading contract never requests. Leave it disabled for this release.

## Why this setup

Use the [MCP authorization profile](https://modelcontextprotocol.io/specification/latest/basic/authorization) and OAuth authorization code flow with PKCE S256. Twiggy /mcp is the protected resource. A managed authorization server handles login, client authorization and token issuance. The agent never sees a password or a usable token.

[Supabase supports MCP authentication](https://supabase.com/docs/guides/auth/oauth-server/mcp-authentication), but its [documented default audience and scope support](https://supabase.com/docs/guides/auth/oauth-server/oauth-flows) require further work to demonstrate a resource-specific token and tool permissions. For the Auth0 tenant enable the [Resource Parameter Compatibility Profile](https://support.auth0.com/center/s/article/mcp-audience-error-with-auth0). Create an API whose identifier is the exact deployed HTTPS MCP URL. Prove the resulting token audience and scopes in a test tenant. Never weaken validation if a provider configuration fails.

## Principal types

| Caller | Credential | Access boundary |
|---|---|---|
| External MCP client | User-delegated OAuth access token | Granted scopes, local user resolved from verified issuer and subject |
| Genie | Backend-held per-user MCP OAuth access token | Web session identifies the user. Its associated MCP grant authorizes tool calls |
| Assessment runner | Opaque credential issued by POST /api/eval/token | Separate test issuer path, fresh synthetic account, simulated MCP commerce only. Never authorizes ordinary accounts, paid chat or admin routes |

Keep evaluation credentials distinct with a reserved prefix, high entropy, digest-only storage, expiry, revocation, exact resource and scopes. Route by credential class before verification. A failed OAuth verification never falls back to the evaluation verifier. This assessment exception is outside interactive OAuth. Disable it outside the assessment environment. Remove general personal-token minting.

## Discovery and authorization

For illustration, replace https://twiggy.example with the one configured public origin. Do not derive it from incoming Host headers.

```mermaid
sequenceDiagram
    participant C as MCP client
    participant R as Twiggy /mcp
    participant A as Authorization server
    participant U as User
    C->>R: Request without token
    R-->>C: 401 Bearer challenge with resource_metadata
    C->>R: Read public protected resource metadata
    C->>A: Discover issuer, endpoints and PKCE
    C->>A: Authorization code request with resource, scopes and S256 challenge
    A->>U: Sign in and approve client permissions
    U-->>A: Allow or decline
    A-->>C: Exact redirect with code and state, or denial
    C->>A: Exchange code with verifier and same resource
    A-->>C: Audience-bound access token
    C->>R: Bearer access token on each request
    R-->>C: Authorized tool result
```

1. Publish GET /.well-known/oauth-protected-resource/mcp without authentication. Include resource equal to https://twiggy.example/mcp, authorization_servers containing the trusted issuer URL, scopes_supported and bearer_methods_supported containing header. Return a Bearer WWW-Authenticate challenge with the absolute resource_metadata URL and required scope on missing credentials.
2. Support metadata discovery through the selected issuer's OAuth authorization server or OIDC discovery document. The Genie client verifies issuer, endpoints and S256 support. Use a configured trusted issuer, fixed redirect URIs, single-use state, OIDC nonce for login and an independent PKCE verifier per request. Validate response issuer against recorded metadata according to the MCP profile.
3. Pre-register the confidential Genie backend callback /api/auth/callback and the exact redirect advertised by the chosen Inspector build as a separate public client. No embedded secret for a public client. Follow [MCP registration options](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization/client-registration) for later clients. Pre-registration limits unconfigured clients. Automatic onboarding requires a separate test of supported registration methods, redirect validation, consent display, quotas and revocation.
4. Include resource=https://twiggy.example/mcp in authorization and token requests. Request only needed scopes. Bind each grant to its subject, client and resource. Denial returns the user to the previous screen with no side effect. Client authorization grants permission to use tools. It cannot confirm any purchase.
5. Genie handles callback and token exchange server-side. Use a Secure, HttpOnly, SameSite=Lax session cookie, regenerate the session after login and protect unsafe browser requests with CSRF and origin checks. Keep access and optional rotating refresh tokens encrypted server-side. Validate identity consistently across login and tool grants. Reauthorize when refresh fails. Logout clears the local session and its linked grants. Offer disconnect for connected apps and explain remaining access-token lifetime.
6. For every MCP request validate signature with trusted issuer keys, allowed algorithm, exact issuer, intended resource audience, expiry, not-before when present, subject and scopes. Reject ID tokens, ordinary browser tokens, query-string credentials and foreign API tokens. Never forward inbound bearer credentials to Gemini or downstream services. Resolve the owner from the verified principal before any lookup.

## Permissions and failure behaviour

| Scope | Tools |
|---|---|
| profile:read | get_profile |
| profile:write | save_profile |
| catalog:read | search_restaurants, get_menu |
| cart:read | view_cart |
| cart:write | add_to_cart |
| orders:preview | preview_order |
| orders:place | place_order |
| orders:read | track_order, get_order_history |
| orders:cancel | cancel_order |

Describe permissions in user language on consent. Start discovery with catalog:read. Request additional scopes at the relevant action or through an explicit ordering grant. Restrict tools/list to authorized tools and enforce again on tools/call. Return 401 for expired or invalid bearer credentials. Return 403 with insufficient_scope, required scope and resource metadata for missing permission. On renewed access restore the cart and recheck the active review before any mutation. Never auto-submit an outstanding purchase after login. Existing confirmation, budget and allergy policies apply independently of permissions.

## Release tests

- Inspect an unauthenticated 401, fetch protected resource metadata and issuer metadata, validate resource consistency, and complete authorization in Genie and Inspector. Verify the selected Inspector build can send resource on both requests. Record versions and redacted evidence.
- Reject wrong issuer, audience, expired token, unauthorized client, wrong subject, missing scope, malformed bearer, replayed callback, changed redirect, verifier mismatch and consent denial. Check key rotation, logout and revoked grants. Verify no credentials in URLs, traces, model context or analytics.
- Verify a read-only connection cannot place or cancel and a fully scoped client cannot skip review. Test user isolation, evaluation token compatibility and two independent sessions. Check missing permissions on direct invocation even when a tool is hidden.
- Test the [current HTTP protocol](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http) with per-request metadata and the evaluator's older initialization handshake where supported. Pin a tested SDK/client pair. Record any compatibility gap before claiming support.
