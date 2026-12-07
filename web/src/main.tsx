import React from "react";
import { createRoot } from "react-dom/client";
import "@fontsource/ibm-plex-sans/latin-ext-400.css";
import "@fontsource/ibm-plex-sans/latin-ext-500.css";
import "@fontsource/ibm-plex-sans/latin-ext-600.css";
import "@fontsource/ibm-plex-sans/latin-400.css";
import "@fontsource/ibm-plex-sans/latin-500.css";
import "@fontsource/ibm-plex-sans/latin-600.css";
import "maplibre-gl/dist/maplibre-gl.css";
import "./theme";
import "./styles.css";
import App from "./App";
import { AppProvider } from "./context";
import { AuthProvider } from "./auth";
import { TeamProvider } from "./team";
import { LiveProvider } from "./live/store";
import { registerSW } from "./offline/register";
import "./offline/cabin";

registerSW();

createRoot(document.getElementById("root")!).render(<AuthProvider><TeamProvider><LiveProvider><AppProvider><App /></AppProvider></LiveProvider></TeamProvider></AuthProvider>);
