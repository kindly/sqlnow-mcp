import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { TableApp } from "./TableApp";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <TableApp />
  </StrictMode>
);
