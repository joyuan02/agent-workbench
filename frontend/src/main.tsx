import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import "./styles.css";

ReactDOM.createRoot(document.getElementById("root")!, {
  // Local boundaries show safe recovery information; raw errors may contain private data.
  onCaughtError() {},
}).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
