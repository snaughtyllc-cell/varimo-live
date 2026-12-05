import type { Metadata } from "next";
import "@fontsource/instrument-serif/400-italic.css";
import { LandingClient } from "./landing/LandingClient";
import "./landing/landing.css";
export const metadata: Metadata = {
 title: "varimo — The spoofing web app for video variations",
 description: "Spoofing is still highly manual. varimo is the web app that turns one master into a pack of real originals — in a shared workspace with your VAs, or automatically through Google Drive.",
 alternates: {canonical: "https://www.varimo.io/"},
};
export default function LandingPage() { return <div><LandingClient /></div>; }
