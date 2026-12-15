import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import "./styles.css";

const mode = new URLSearchParams(location.search).get("window") === "command" ? "command" : "overlay";
document.documentElement.dataset.window = mode;
document.body.dataset.window = mode;

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
