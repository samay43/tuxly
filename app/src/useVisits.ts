import { useEffect, useState } from "react";

/** Goes up each time the user comes back to the window. Something else can have changed by then. */
export function useVisits(): number {
  const [visits, setVisits] = useState(0);
  useEffect(() => {
    const onFocus = () => setVisits((count) => count + 1);
    window.addEventListener("focus", onFocus);
    return () => window.removeEventListener("focus", onFocus);
  }, []);
  return visits;
}
