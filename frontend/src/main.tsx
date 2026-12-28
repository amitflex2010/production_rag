import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import { App } from "./App";
import { oidcAuth } from "./auth";
import "./styles.css";

const root = document.getElementById("root");
if (!root) {
  throw new Error("Missing #root element");
}

const auth = oidcAuth();

createRoot(root).render(
  <StrictMode>
    <App auth={auth} />
  </StrictMode>,
);
