import { readFileSync, writeFileSync } from "node:fs";
const read = (name) =>
  JSON.parse(
    readFileSync(
      "../1797832421911-twiggy_genie_v1/twiggy_genie_v1/" + name + ".json",
      "utf8",
    ),
  );
const places = new Map(
  read("restaurants")
    .filter((r) => r.is_open)
    .map((r) => [r.id, r]),
);
const menu = read("dishes")
  .filter((d) => places.has(d.restaurant_id))
  .map((d) => {
    const r = places.get(d.restaurant_id);
    return {
      ...d,
      place: r.name,
      city: r.city,
      cuisine: r.cuisine,
      stars: r.rating,
    };
  });
writeFileSync("src/catalogue.json", JSON.stringify(menu));
