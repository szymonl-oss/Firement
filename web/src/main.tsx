import React from "react";
import { createRoot } from "react-dom/client";
import "maplibre-gl/dist/maplibre-gl.css";
import "./styles.css";
import App from "./App";
import { AppProvider } from "./context";
import { AuthProvider } from "./auth";

createRoot(document.getElementById("root")!).render(<AuthProvider><AppProvider><App /></AppProvider></AuthProvider>);
