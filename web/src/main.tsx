import { useState, useEffect } from "react";
import { createRoot } from "react-dom/client";
import {
  Soup,
  MapPin,
  Menu,
  X,
  MessageSquarePlus,
  History,
  ReceiptText,
  SlidersHorizontal,
  ArrowUpRight,
  Check,
} from "lucide-react";
import "@fontsource-variable/bricolage-grotesque";
import "@fontsource-variable/dm-sans";
import "./style.css";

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
const initial = {
  city: cities[0],
  address: "Bengaluru demo address",
  diet: diets[0],
  avoid: ["peanut"],
  budget: 500,
};
export type Profile = typeof initial;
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
  save,
}: {
  profile: Profile;
  onboard: boolean;
  save: (p: Profile) => void;
}) {
  const [p, set] = useState(profile);
  return (
    <form
      className="page"
      onSubmit={(e) => {
        e.preventDefault();
        save(p);
      }}
    >
      <h1>{onboard ? "How do you like to eat?" : "Profile and preferences"}</h1>
      <p>Choose a demo location and tell Genie what to leave out.</p>
      <div className="columns">
        <section>
          <h2>Delivery location</h2>
          <label>
            Delivery city
            <select
              value={p.city}
              onChange={(e) =>
                set({
                  ...p,
                  city: e.target.value,
                  address: e.target.value + " demo address",
                })
              }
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
          <button
            type="button"
            onClick={() => set({ ...p, address: p.city + " demo address" })}
          >
            <MapPin />
            Use demo location
          </button>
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
      <div className="wrap">
        <button className="primary">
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
function App() {
  const [route, setRoute] = useState(location.hash.slice(1) || "home");
  const [profile, setProfile] = useState(initial);
  const [signed, setSigned] = useState(false);
  const [open, setOpen] = useState(false);
  const [connected, connect] = useState(true);
  const [prompt, setPrompt] = useState(
    "Something spicy under ₹300, no peanuts",
  );
  const [pending, ask] = useState("");
  useEffect(() => {
    const nav = () => {
      setOpen(false);
      setRoute(location.hash.slice(1) || "home");
      window.scrollTo(0, 0);
    };
    window.addEventListener("hashchange", nav);
    return () => window.removeEventListener("hashchange", nav);
  }, []);
  useEffect(() => {
    if (route === "logout") {
      setSigned(false);
      setProfile(initial);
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
            <h1>Welcome back</h1>
            <p>
              Explore Twiggy Genie with a local demo account. Auth0 sign-in is
              coming soon.
            </p>
            <button
              className="primary"
              onClick={() => {
                setSigned(true);
                go("chat");
              }}
            >
              Continue in demo
            </button>
            <p>
              <a href="#onboard">Create demo profile</a>
            </p>
            <details>
              <summary>Need help signing in?</summary>Use the demo without
              credentials. Refreshing clears this session.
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
            AK
          </a>
        ) : (
          <a href="#login" className="button" onClick={() => ask("")}>
            Sign in
          </a>
        )}
      </header>
      {home ? (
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
          </section>
          <picture>
            <source media="(max-width:760px)" srcSet="/dosa-mobile.jpg" />
            <img
              src="/dosa.jpg"
              alt="Masala dosa with sambar and chutneys on a banana leaf"
            />
          </picture>
        </main>
      ) : (
        <div className={nav ? "shell" : ""}>
          {nav && (
            <nav
              className={open ? "expanded" : ""}
              onClick={() => setOpen(false)}
            >
              <a href="#new">
                <MessageSquarePlus />
                New chat
              </a>
              <a href="#recent">
                <History />
                Recent chats
              </a>
              <a href="#orders">
                <ReceiptText />
                Orders
              </a>
              <a href="#profile">
                <SlidersHorizontal />
                Preferences
              </a>
              <small>Local demo</small>
            </nav>
          )}
          {page === "onboard" || page === "profile" ? (
            <Preferences
              profile={profile}
              onboard={page === "onboard"}
              save={(p) => {
                setSigned(true);
                setProfile(p);
                go("chat");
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
                Demo permissions for Aarav Kulkarni · {profile.city}. No
                external access is granted.
              </p>
              <h2>
                MCP Inspector · {connected ? "Connected" : "Disconnected"}
              </h2>
              <ul>
                <li>Browse menus and dietary details</li>
                <li>Edit your cart</li>
                <li>
                  Preview, place, track and cancel simulated orders with your
                  approval
                </li>
              </ul>
              <div className="wrap">
                {page === "consent" ? (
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
          ) : (
            <main className="page">
              <h1>What sounds good?</h1>
              {pending}
            </main>
          )}
        </div>
      )}
    </>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
