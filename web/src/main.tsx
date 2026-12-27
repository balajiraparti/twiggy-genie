import { useState, useEffect, useRef } from "react";
import {
  createConversationApi,
  createEvalSession,
  disconnectAuthGrantApi,
  fromApiProfile,
  getAuthGrantsApi,
  getAuthSessionApi,
  listConversationsApi,
  logoutAuthApi,
  passwordAuthApi,
  saveProfileApi,
  serverReady,
  setApiCsrf,
  type ApiSession,
  type UiProfile,
} from "./api";
import { cityAt, currentPosition, kmFromCity, SERVICE_KM } from "./location";
import { LiveWorkspace } from "./LiveWorkspace";
import "./workspace.css";
import { createRoot } from "react-dom/client";
import {
  Soup,
  LocateFixed,
  MapPin,
  Menu,
  X,
  MessageSquarePlus,
  History,
  ReceiptText,
  SlidersHorizontal,
  ArrowUpRight,
  Check,
  UserRound,
  ShieldCheck,
  Leaf,
  Info,
} from "lucide-react";
import "@fontsource-variable/bricolage-grotesque";
import "@fontsource-variable/dm-sans";
import "./style.css";
import "./polish.css";

export const go = (page: string) => {
  location.hash = page;
};
const cities = ["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"];
const diets = ["Vegetarian", "Jain", "Eggetarian", "Non-vegetarian"];
const allergens = [
  "peanut",
  "tree_nut",
  "dairy",
  "soy",
  "gluten",
  "shellfish",
  "egg",
];
const initial: UiProfile = {
  city: cities[0],
  address: "Bengaluru demo address",
  diet: diets[0],
  avoid: ["peanut"],
  budget: 500,
};
export type Profile = UiProfile;
function Logo() {
  return (
    <a href="#home" className="brand">
      <Soup size={30} />
      Twiggy Genie
    </a>
  );
}
function Preferences({
  profile,
  onboard,
  problem,
  save,
}: {
  profile: Profile;
  onboard: boolean;
  problem: string;
  save: (p: Profile) => void;
}) {
  const [p, set] = useState(profile);
  const [locating, setLocating] = useState(false);
  const [locationNote, setLocationNote] = useState("");
  // A position that arrives after the diner chose something else is dropped.
  const request = useRef(0);
  const away = p.lat === undefined ? 0 : kmFromCity(p.city, p.lat, p.lng!);

  function demoLocation(city: string) {
    request.current++;
    setLocating(false);
    setLocationNote("");
    set((old) => ({
      ...old,
      city,
      address: city + " demo address",
      lat: undefined,
      lng: undefined,
    }));
  }

  async function shareLocation() {
    const mine = ++request.current;
    setLocating(true);
    setLocationNote("");
    try {
      const { coords } = await currentPosition();
      if (mine !== request.current) return;
      const lat = Number(coords.latitude.toFixed(6));
      const lng = Number(coords.longitude.toFixed(6));
      set((old) => ({
        ...old,
        city: cityAt(lat, lng) || old.city,
        address: old.address.endsWith(" demo address")
          ? "My current location"
          : old.address,
        lat,
        lng,
      }));
      setLocationNote(
        `Location found, accurate to about ${Math.ceil(coords.accuracy)} m. Save to keep it.`,
      );
    } catch (err) {
      if (mine !== request.current) return;
      setLocationNote(
        (err as { code?: number }).code === 1
          ? "Location permission is blocked. Allow it in your browser's site settings, then try again."
          : "Your location could not be read. Please try again.",
      );
    }
    setLocating(false);
  }

  return (
    <form
      className="page"
      onSubmit={(e) => {
        e.preventDefault();
        save(p);
      }}
    >
      <h1>{onboard ? "How do you like to eat?" : "Profile and preferences"}</h1>
      <p>Set your delivery location and tell Genie what to leave out.</p>
      <div className="columns">
        <section>
          <h2>Delivery location</h2>
          <label>
            Delivery city
            <select
              value={p.city}
              onChange={(e) => demoLocation(e.target.value)}
            >
              {cities.map((c) => (
                <option key={c}>{c}</option>
              ))}
            </select>
          </label>
          <label>
            Delivery address
            <input
              required
              pattern=".*\S.*"
              value={p.address}
              onChange={(e) => set({ ...p, address: e.target.value })}
            />
          </label>
          <div className="wrap">
            <button type="button" disabled={locating} onClick={shareLocation}>
              <LocateFixed />
              {locating ? "Finding you…" : "Use my current location"}
            </button>
            <button type="button" onClick={() => demoLocation(p.city)}>
              <MapPin />
              Use demo location
            </button>
          </div>
          {p.lat === undefined &&
          p.mapped &&
          p.city === profile.city &&
          p.address === profile.address ? (
            <p>
              Delivery times are estimated from the area in your address. Map
              data ©{" "}
              <a href="https://www.openstreetmap.org/copyright">
                OpenStreetMap contributors
              </a>
              .
            </p>
          ) : p.lat === undefined ? (
            <p>
              Using a demo point in {p.city}. To measure distance from where you
              are, share your location. Your browser will ask you first.
            </p>
          ) : (
            <p>
              Your location: {p.lat.toFixed(5)}, {p.lng!.toFixed(5)}
            </p>
          )}
          {away > SERVICE_KM && (
            <p role="alert">
              You are about {Math.round(away)} km from the restaurants in{" "}
              {p.city}, so delivery estimates will be very long. Use the demo
              location to try the menu.
            </p>
          )}
          <p role="status">{locationNote}</p>
        </section>
        <section>
          <h2>Dietary preferences</h2>
          <fieldset>
            <legend>Dietary preference</legend>
            <div className="wrap">
              {diets.map((d) => (
                <button
                  key={d}
                  type="button"
                  aria-pressed={p.diet === d}
                  onClick={() => set({ ...p, diet: d })}
                >
                  {d}
                </button>
              ))}
            </div>
          </fieldset>
          <fieldset>
            <legend>Allergens to avoid</legend>
            <div className="wrap">
              {allergens.map((a) => (
                <button
                  key={a}
                  type="button"
                  aria-pressed={p.avoid.includes(a)}
                  onClick={() =>
                    set({
                      ...p,
                      avoid: p.avoid.includes(a)
                        ? p.avoid.filter((v) => v !== a)
                        : [...p.avoid, a],
                    })
                  }
                >
                  {p.avoid.includes(a) && <Check />}
                  {a === "tree_nut"
                    ? "Tree nuts"
                    : a[0].toUpperCase() + a.slice(1)}
                </button>
              ))}
            </div>
          </fieldset>
          <label>
            Default budget per meal (₹)
            <input
              type="number"
              min="1"
              required
              value={p.budget || ""}
              onChange={(e) => set({ ...p, budget: Number(e.target.value) })}
            />
          </label>
        </section>
      </div>
      {problem && <p role="alert">{problem}</p>}
      <div className="wrap">
        <button className="primary" disabled={locating}>
          {onboard ? "Save and start chatting" : "Save changes"}
        </button>
        {!onboard && (
          <>
            <a href="#apps">Connected apps</a>
            <a href="#logout">Sign out</a>
          </>
        )}
      </div>
    </form>
  );
}
const SESSION_KEY = "twiggy_genie_session_v1";

function loadSaved(): { profile?: Profile; session?: ApiSession } {
  try {
    const saved = JSON.parse(sessionStorage.getItem(SESSION_KEY) || "{}");
    return saved.session?.conversationId ? saved : {};
  } catch {
    return {};
  }
}

// Genie only ever answers through the server. When it can't, say why.
function startProblem(code?: string) {
  if (code === "GENIE_DISABLED")
    return "The server is running, but Genie is switched off. Set ENABLE_GENIE=true and restart it.";
  if (code === "EVAL_DISABLED")
    return "Demo accounts are switched off on this server. Please sign in instead.";
  if (code === "OFFLINE")
    return import.meta.env.DEV
      ? "Genie's server isn't running or can't reach its database. Start it with scripts\\start.ps1, then try again."
      : "Genie is offline right now. Please try again in a minute.";
  return "The demo account could not be created. Please try again.";
}

const AUTH_ERRORS: Record<string, string> = {
  access_denied: "Access was declined. Nothing changed on your account.",
  invalid_state: "That sign-in link expired. Please try again.",
  token_exchange_failed: "Sign-in could not be completed. Please try again.",
};

const PASSWORD_ERRORS: Record<string, string> = {
  INVALID_CREDENTIALS: "That email and password do not match.",
  EMAIL_NOT_CONFIRMED: "Open the confirmation link sent to your email, then log in.",
  EMAIL_TAKEN: "That email already has an account. Log in instead.",
  WEAK_PASSWORD: "Choose a stronger password.",
  EMAIL_REJECTED: "That email address was not accepted. Try another one.",
  VALIDATION_ERROR: "Enter a valid email and a password of at least 6 characters.",
  SIGNUP_DISABLED: "New sign-ups are switched off right now.",
  RATE_LIMITED: "Too many attempts. Wait a few minutes, then try again.",
};

function PasswordForm({
  creating,
  setCreating,
  signedIn,
}: {
  creating: boolean;
  setCreating: (v: boolean) => void;
  signedIn: () => Promise<void>;
}) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");

  return (
    <form
      onSubmit={async (e) => {
        e.preventDefault();
        setBusy(true);
        setNote("");
        try {
          const res = await passwordAuthApi(creating ? "signup" : "password", email.trim(), password);
          if (res.signed_in) await signedIn();
          else {
            setCreating(false);
            setNote("Check your email, open the confirmation link, then log in here.");
          }
        } catch (err) {
          setNote(PASSWORD_ERRORS[(err as { code?: string }).code || ""] || "Sign-in is not available right now. Please try again.");
        } finally {
          setBusy(false);
        }
      }}
    >
      <label>
        Email
        <input type="email" name="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
      </label>
      <label>
        Password
        <input
          type="password"
          name="password"
          autoComplete={creating ? "new-password" : "current-password"}
          required
          minLength={6}
          maxLength={72}
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
      </label>
      {note && <p role="alert">{note}</p>}
      <div className="wrap">
        <button className="primary" disabled={busy}>
          {busy ? "Please wait…" : creating ? "Sign up" : "Log in"}
        </button>
        <button
          type="button"
          onClick={() => {
            setCreating(!creating);
            setNote("");
          }}
        >
          {creating ? "I already have an account" : "Create an account"}
        </button>
      </div>
    </form>
  );
}

// Auth0 callbacks return to addresses such as #login?auth_error=access_denied.
function readHash() {
  const [route, query] = location.hash.slice(1).split("?");
  const code = new URLSearchParams(query).get("auth_error");
  return {
    route: route || "home",
    error: code ? AUTH_ERRORS[code] || "Sign-in failed. Please try again." : "",
  };
}

function App() {
  const saved = loadSaved();
  const [route, setRoute] = useState(readHash().route);
  const [problem, setProblem] = useState(readHash().error);
  const [profile, setProfile] = useState<Profile>(saved.profile || initial);
  const [session, setSession] = useState<ApiSession | null>(saved.session || null);
  const [signed, setSigned] = useState(Boolean(saved.session));
  const [connecting, setConnecting] = useState(false);
  // Until this settles, a form could be filled in for the wrong account.
  const [checking, setChecking] = useState(true);
  const [open, setOpen] = useState(false);
  const [connected, connect] = useState(true);
  const [authInfo, setAuthInfo] = useState({ auth0: false, password: false, eval: true });
  const [creating, setCreating] = useState(false);
  const [grantInfo, setGrantInfo] = useState<{ scopes: string[]; expires_in_seconds: number } | null>(null);
  const [prompt, setPrompt] = useState(
    "Something spicy under ₹300, no peanuts",
  );
  const [pending, ask] = useState("");

  useEffect(() => {
    if (session?.csrfToken) setApiCsrf(session.csrfToken);
    else setApiCsrf("");
  }, [session?.csrfToken]);

  async function loadAccount() {
    await getAuthSessionApi().then(async (info) => {
      if (!info) return;
      if (!info.authenticated && saved.session?.authMode === "account") {
        // The server session ended. Never keep showing the previous account.
        setSigned(false);
        setSession(null);
      }
      setAuthInfo({
        auth0: info.auth0_enabled,
        password: Boolean(info.password_enabled),
        eval: info.eval_enabled,
      });
      if (info.authenticated && info.user) {
        setApiCsrf(info.csrf_token);
        const [recent] = await listConversationsApi("");
        const conv = recent || (await createConversationApi(""));
        setProfile(fromApiProfile(info.user.profile));
        setSession({
          token: "",
          conversationId: conv.conversation_id,
          revision: info.user.revision,
          authMode: "account",
          csrfToken: info.csrf_token,
        });
        connect(Boolean(info.mcp_grant?.connected));
        if (info.mcp_grant?.connected) {
          setGrantInfo({
            scopes: info.mcp_grant.scopes,
            expires_in_seconds: info.mcp_grant.expires_in_seconds,
          });
        }
        setSigned(true);
        if (!info.onboarding_complete) go("onboard");
        else if (location.hash.startsWith("#login")) go("chat");
      }
    });
  }

  useEffect(() => {
    loadAccount()
      .catch(() => setProblem("Your account could not be loaded. Please refresh."))
      .finally(() => setChecking(false));
  }, []);

  useEffect(() => {
    if (session?.authMode === "account" && (route === "apps" || route === "consent")) {
      getAuthGrantsApi()
        .then((g) => {
          connect(g.connected);
          setGrantInfo(g.connected ? { scopes: g.scopes, expires_in_seconds: g.expires_in_seconds } : null);
        })
        .catch(() => {});
    }
  }, [route, session?.authMode]);

  useEffect(() => {
    try {
      if (signed && session) {
        sessionStorage.setItem(SESSION_KEY, JSON.stringify({ profile, session }));
      } else {
        sessionStorage.removeItem(SESSION_KEY);
      }
    } catch {
      /* ignore storage failure */
    }
  }, [signed, session, profile]);

  async function startSession(nextProfile: Profile) {
    setConnecting(true);
    setProblem("");
    try {
      if (!(await serverReady())) {
        setProblem(startProblem("OFFLINE"));
        return;
      }
      const res = await createEvalSession(nextProfile);
      setProfile(res.profile);
      setSession({
        token: res.token,
        conversationId: res.conversationId,
        revision: res.revision,
      });
      setSigned(true);
      go("chat");
    } catch (err) {
      setProblem(startProblem((err as { code?: string }).code));
    } finally {
      setConnecting(false);
    }
  }
  useEffect(() => {
    const nav = () => {
      setOpen(false);
      const next = readHash();
      setRoute(next.route);
      setProblem(next.error);
      window.scrollTo(0, 0);
    };
    window.addEventListener("hashchange", nav);
    return () => window.removeEventListener("hashchange", nav);
  }, []);
  useEffect(() => {
    if (route === "logout") {
      if (session?.authMode === "account") {
        logoutAuthApi().catch(() => {});
      }
      setApiCsrf("");
      setSigned(false);
      setSession(null);
      setProfile(initial);
      setCreating(false);
      sessionStorage.removeItem(SESSION_KEY);
      ask("");
      setPrompt("");
      connect(true);
      location.replace("#home");
    }
  }, [route]);
  const page =
    !signed && !["home", "login", "onboard"].includes(route) ? "login" : route;
  const home = page === "home";
  if (page === "login")
    return (
      <main className="login">
        <img src="/idli.jpg" alt="Idli and chutney" />
        <section>
          <Logo />
          <div>
            <h1>{creating && authInfo.password ? "Create your account" : "Welcome back"}</h1>
            <p>
              {authInfo.password || authInfo.auth0
                ? "Sign in to keep your preferences and order history, or explore with a demo account."
                : "Explore Twiggy Genie with a demo account."}
            </p>
            {problem && <p role="alert">{problem}</p>}
            {authInfo.password && (
              <PasswordForm
                creating={creating}
                setCreating={setCreating}
                signedIn={async () => {
                  setProblem("");
                  await loadAccount();
                }}
              />
            )}
            {authInfo.auth0 && (
              <p>
                <a className="button primary" href="/api/auth/login">
                  Sign in with Auth0
                </a>
              </p>
            )}
            <button
              className={authInfo.auth0 || authInfo.password ? "" : "primary"}
              disabled={connecting}
              onClick={() => startSession(profile)}
            >
              {connecting ? "Connecting…" : "Continue in demo"}
            </button>
            <p>
              <a href="#onboard">Create demo profile</a>
            </p>
            <details>
              <summary>Need help signing in?</summary>The demo needs no
              credentials and lasts until you close this tab.
            </details>
          </div>
        </section>
      </main>
    );
  const nav = signed && !home && page !== "onboard";
  return (
    <>
      <header>
        {nav && (
          <button
            className="mobile"
            aria-label="Menu"
            onClick={() => setOpen(!open)}
          >
            {open ? <X /> : <Menu />}
          </button>
        )}
        <Logo />
        <span className="spacer" />
        <span className="location">
          <MapPin />
          {profile.city}
        </span>
        {signed ? (
          <a href="#profile" className="avatar" aria-label="Preferences">
            <UserRound />
          </a>
        ) : (
          <a href="#login" className="button" onClick={() => ask("")}>
            Sign in
          </a>
        )}
      </header>
      {home && (
        <main className="hero">
          <section>
            <h1>What are you craving today?</h1>
            <form
              className="request"
              onSubmit={(e) => {
                e.preventDefault();
                if (prompt.trim()) {
                  ask(prompt.trim());
                  go(signed ? "chat" : "login");
                }
              }}
            >
              <input
                required
                aria-label="Describe what you are craving"
                placeholder="Describe what you want to eat"
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
              />
              <button className="primary">
                Ask Genie <ArrowUpRight />
              </button>
            </form>
            <div className="wrap">
              {["Quick lunch", "Light dinner", "Something sweet"].map((s) => (
                <button key={s} onClick={() => setPrompt(s)}>
                  {s}
                </button>
              ))}
            </div>
            <ul className="trust">
              <li>
                <ShieldCheck />
                Nothing is ordered until you say yes
              </li>
              <li>
                <Leaf />
                Respects your diet and allergens
              </li>
              <li>
                <Info />
                Demo orders, nothing is charged
              </li>
            </ul>
          </section>
          <picture>
            <source media="(max-width:760px)" srcSet="/dosa-mobile.jpg" />
            <img
              src="/dosa.jpg"
              alt="Masala dosa with sambar and chutneys on a banana leaf"
            />
          </picture>
        </main>
      )}
      <div hidden={home} className={nav ? "shell" : ""}>
        {nav && (
          <nav
            className={open ? "expanded" : ""}
            onClick={() => setOpen(false)}
          >
            <a href="#new">
              <MessageSquarePlus />
              New chat
            </a>
            <a href="#recent" aria-current={page === "recent" ? "page" : undefined}>
              <History />
              Recent chats
            </a>
            <a href="#orders" aria-current={page === "orders" || page.startsWith("order-") ? "page" : undefined}>
              <ReceiptText />
              Orders
            </a>
            <a href="#profile" aria-current={page === "profile" ? "page" : undefined}>
              <SlidersHorizontal />
              Preferences
            </a>
          </nav>
        )}
        {checking && (page === "onboard" || page === "profile") ? (
          <main className="page">
            <p role="status">Loading your preferences…</p>
          </main>
        ) : page === "onboard" || page === "profile" ? (
          <Preferences
            key={`${session?.authMode || "demo"}-${session?.revision || 0}`}
            profile={profile}
            problem={problem}
            onboard={page === "onboard"}
            save={async (p) => {
              const account = session?.authMode === "account";
              if (session && (page === "profile" || account)) {
                try {
                  const res = await saveProfileApi(session.token, p, session.revision);
                  setSession({ ...session, revision: res.profile.revision });
                  setProfile({ ...p, city: res.profile.city, address: res.profile.address, budget: res.profile.budget ?? p.budget, mapped: res.profile.location_source === "address" });
                  go("chat");
                  return;
                } catch (err) {
                  if (account || (err as { status?: number }).status !== 401) {
                    setProblem("Your changes were not saved. Please try again.");
                    return;
                  }
                  /* An expired demo token falls through to a fresh demo account. */
                }
              }
              await startSession(p);
            }}
          />
        ) : page === "apps" || page === "consent" ? (
          <main className="page narrow">
            <a href="#profile">← Preferences</a>
            <h1>
              {page === "apps"
                ? "Connected apps"
                : "Connect MCP Inspector to Twiggy Genie?"}
            </h1>
            <p>
              {session?.authMode === "account"
                ? "Choose whether Genie may use your account through the Twiggy tools."
                : `Demo permissions for Aarav Kulkarni · ${profile.city}. No external access is granted.`}
            </p>
            {problem && <p role="alert">{problem}</p>}
            <h2>{session?.authMode === "account" ? "Genie" : "MCP Inspector"} · {connected ? "Connected" : "Disconnected"}</h2>
            <ul>
              <li>Browse menus and dietary details</li>
              <li>Edit your cart</li>
              <li>
                Preview, place, track and cancel simulated orders with your
                approval
              </li>
            </ul>
            {session?.authMode === "account" && grantInfo && (
              <p>
                <small>
                  Active scopes: {grantInfo.scopes.join(", ") || "none"} ·{" "}
                  Expires in {grantInfo.expires_in_seconds}s
                </small>
              </p>
            )}
            <div className="wrap">
              {session?.authMode === "account" ? (
                connected ? (
                  <button
                    onClick={async () => {
                      await disconnectAuthGrantApi();
                      connect(false);
                      setGrantInfo(null);
                    }}
                  >
                    Disconnect
                  </button>
                ) : (
                  <a className="button primary" href="/api/auth/login/mcp">
                    Connect with Auth0
                  </a>
                )
              ) : page === "consent" ? (
                <>
                  <button
                    className="primary"
                    onClick={() => {
                      connect(true);
                      go("apps");
                    }}
                  >
                    Allow access
                  </button>
                  <a href="#apps">Cancel</a>
                </>
              ) : connected ? (
                <button onClick={() => connect(false)}>Disconnect</button>
              ) : (
                <a className="button primary" href="#consent">
                  Connect
                </a>
              )}
              <a href="#chat">Back to chat</a>
            </div>
          </main>
        ) : null}
        {signed && session && (
          <LiveWorkspace
            page={page}
            profile={profile}
            prompt={pending}
            consume={() => ask("")}
            session={session}
            onSelectConversation={(cid) => {
              setSession({ ...session, conversationId: cid });
            }}
          />
        )}
      </div>
    </>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
