# Twiggy Genie screen tour

Follow the [setup guide](../README.md#local-screen-preview). The 19 desktop frames and six phone frames share React components. The preview uses local hash navigation and one temporary demo session. On narrow screens use Menu for navigation and View cart for the bottom drawer.

## UI1 · Entry and account

| Stitch frame | How to reach it |
|---|---|
| Homepage · desktop and mobile | Start at the root. Edit the prompt or choose a suggestion. |
| Sign-in gateway | Ask Genie retains the request. Sign in starts with a blank conversation. |
| First-time onboarding | Choose Create demo profile, select a city and diet, then save. |
| Profile and preferences | Select the AK avatar. Changing preferences drops incompatible items from the cart. |
| Connected apps | Open Preferences and choose Connected apps. |
| OAuth consent | Disconnect the simulated MCP Inspector, then choose Connect. Cancel or allow access. |

## UI2 · Discovery, chat and cart

| Stitch frame | How to reach it |
|---|---|
| Empty chat | Choose New chat. |
| Dish names only · desktop and signed-in mobile chat | Submit the homepage example and continue in demo. Expand Schezwan Fried Rice to see its details and add it. |
| Restaurant discovery | Enter “Nearby restaurants” and filter by price or rating. |
| Royal Co 19 menu | Open View menu on Royal Co 19 in Bengaluru. Search for rice. Listings with the same name retain separate IDs. |
| Activity · desktop and mobile | Switch tabs after a request. Inspect simulated events without repeating the action. |
| Soy allergy block | Enter “Chinese food, allergic to soy” and try other cuisines. |
| Budget guardrail | With one ₹286 serving and the ₹500 default, enter “Make it two”. Keep one or allow the higher total. |
| Mobile cart drawer | Tap View cart, adjust quantities and review the total. |

## UI3 · Checkout and orders

| Stitch frame | How to reach it |
|---|---|
| Review · desktop and mobile | Choose Review order. Edit, decline or confirm within five minutes. |
| High-value confirmation | Set the budget to ₹3,000 in Preferences and add eight ₹286 servings. Confirm the ₹2,288 review to open the second prompt. |
| Order detail · desktop and mobile | Place a simulated order. The first receipt is TG-2041. |
| Cancel dialog | Choose Cancel order within 45 seconds. Keep or cancel the order. |
| Order history | Open Orders to inspect active orders and past receipts from this session. |
| Delivered receipt | Leave an order active for two minutes, then open its receipt from history. |

The review illustrates delivery as the longest prep time plus 12 minutes. The independent demo clock advances to accepted at 10 seconds, preparing at 45, out for delivery at 90 and delivered at 120. All times and decisions are illustrative. Real authorization, agent streaming, persistent receipts and server validation remain future work.
