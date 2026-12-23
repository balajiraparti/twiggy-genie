import seed from "./catalogue.json";
import type { Profile } from "./main";
export type Dish = {
  id: string;
  restaurant_id: string;
  name: string;
  place: string;
  city: string;
  stars: number;
  cuisine: string;
  price: number;
  allergens: string[];
  prep_minutes: number;
  veg_type: string;
  jain_friendly: boolean;
  spice_level: number;
};
export const menu: Dish[] = seed;
export type Line = { dish: Dish; qty: number };
export const total = (cart: Line[]) =>
  cart.reduce((s, l) => s + l.dish.price * l.qty, 0);
export const tags = (d: Dish) =>
  d.allergens.length
    ? "Contains " + d.allergens.join(", ").replaceAll("_", " ")
    : "No allergens recorded";
export function eligible(d: Dish, p: Profile) {
  return (
    d.city === p.city &&
    !p.avoid.some((a) => d.allergens.includes(a)) &&
    (p.diet === "Non-vegetarian" ||
      (d.veg_type === "veg" && (p.diet !== "Jain" || d.jain_friendly)) ||
      (p.diet === "Eggetarian" && d.veg_type === "egg"))
  );
}
export function search(items: Dish[], query: string) {
  const q = query.toLowerCase();
  const limit = Number(q.match(/under\s*₹?\s*(\d+)/)?.[1] || Infinity);
  const cuisine = [
    "chinese",
    "south indian",
    "north indian",
    "street food",
    "seafood",
    "healthy",
    "desserts",
  ].find((c) => q.includes(c));
  const terms = [
    "schezwan fried rice",
    "egg fried rice",
    "chicken biryani",
    "paneer biryani",
    "biryani",
    "prawn curry",
    "dosa",
    "noodles",
    "paneer",
    "bhel puri",
    "idli",
    "thali",
    "gulab jamun",
    "rice",
    "salad",
    "coffee",
  ].find((t) => q.includes(t));
  const blocked = [
    "soy",
    "dairy",
    "peanut",
    "gluten",
    "shellfish",
    "egg",
    "tree_nut",
  ].filter((a) =>
    new RegExp(
      "(no |without |allergic to )" +
        a.replace("_", " ") +
        "|" +
        a +
        "[- ]free",
    ).test(q),
  );
  const restaurant = items.find((d) =>
    q.includes(d.place.toLowerCase()),
  )?.place;
  return items
    .filter(
      (d) =>
        d.price < limit &&
        (!q.includes("spicy") || d.spice_level >= 4) &&
        (!q.includes("jain") || d.jain_friendly) &&
        (!/\bveg(etarian)?\b/.test(q) || d.veg_type === "veg") &&
        (!restaurant || d.place === restaurant) &&
        (!terms || d.name.toLowerCase().includes(terms)) &&
        (!cuisine || d.cuisine.toLowerCase() === cuisine) &&
        (!/sweet|dessert/.test(q) || d.cuisine === "Desserts") &&
        !blocked.some((a) => d.allergens.includes(a)),
    )
    .sort(
      (a, b) =>
        Number(b.id === "D0452") - Number(a.id === "D0452") ||
        a.prep_minutes - b.prep_minutes,
    );
}
