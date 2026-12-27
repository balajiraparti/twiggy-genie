// The average restaurant position in each city of the supplied dataset.
const CENTRES: Record<string, [number, number]> = {
  Bengaluru: [12.968, 77.5871],
  Chennai: [13.0689, 80.2747],
  Delhi: [28.6225, 77.2146],
  Hyderabad: [17.3892, 78.4804],
  Mumbai: [19.059, 72.8782],
  Pune: [18.5116, 73.8745],
};

// Restaurants sit within about 12 km of their centre.
export const SERVICE_KM = 50;

export function kmFromCity(city: string, lat: number, lng: number) {
  const rad = Math.PI / 180;
  const [cLat, cLng] = CENTRES[city];
  const a =
    Math.sin(((lat - cLat) * rad) / 2) ** 2 +
    Math.cos(lat * rad) *
      Math.cos(cLat * rad) *
      Math.sin(((lng - cLng) * rad) / 2) ** 2;
  return 12742 * Math.asin(Math.min(1, Math.sqrt(a)));
}

/** The served city around this point, if there is one. */
export function cityAt(lat: number, lng: number) {
  return Object.keys(CENTRES).find(
    (city) => kmFromCity(city, lat, lng) <= SERVICE_KM,
  );
}

export function currentPosition(): Promise<GeolocationPosition> {
  return new Promise((resolve, reject) => {
    if (!navigator.geolocation) return reject({ code: 0 });
    // The browser shows its permission prompt here, the first time.
    navigator.geolocation.getCurrentPosition(resolve, reject, {
      enableHighAccuracy: true,
      timeout: 15000,
      maximumAge: 60000,
    });
  });
}
