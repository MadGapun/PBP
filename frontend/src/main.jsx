import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import App from "@/App";
// #1349: die Schrift Inter liegt im Paket (vorher von Google geladen) - kein Abruf nach aussen, und
// jeder Rechner zeigt dieselbe Schrift (unter Linux war die Ersatzschrift breiter, die Liste rutschte unter die Falz).
import "@fontsource/inter/latin-400.css";
import "@fontsource/inter/latin-ext-400.css";
import "@fontsource/inter/latin-500.css";
import "@fontsource/inter/latin-ext-500.css";
import "@fontsource/inter/latin-600.css";
import "@fontsource/inter/latin-ext-600.css";
import "@fontsource/inter/latin-700.css";
import "@fontsource/inter/latin-ext-700.css";
import "@/styles.css";

createRoot(document.getElementById("root")).render(
  <StrictMode>
    <App />
  </StrictMode>
);
