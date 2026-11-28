import { useEffect, useState } from "react";

export type Route = { name: "dashboard" } | { name: "receipt"; id: string };

function parse(): Route {
  const m = window.location.hash.match(/^#\/receipts\/([A-Za-z0-9_-]+)/);
  return m ? { name: "receipt", id: m[1] } : { name: "dashboard" };
}

export function useRoute(): Route {
  const [route, setRoute] = useState<Route>(parse);
  useEffect(() => {
    const on = () => setRoute(parse());
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return route;
}

export function go(path: string) {
  window.location.hash = path;
}
