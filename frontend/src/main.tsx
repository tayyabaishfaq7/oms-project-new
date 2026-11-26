import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import "./styles.css";

// Entry point: mounts the <App /> component into <div id="root"> of index.html.
ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
