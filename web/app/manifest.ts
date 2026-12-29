import type { MetadataRoute } from "next";

export default function manifest(): MetadataRoute.Manifest {
  return {
    name: "J.A.R.V.I.S. — Data Observatory",
    short_name: "J.A.R.V.I.S.",
    description:
      "Autonomous data observatory — crawls, signals, and the brain that keeps them honest.",
    start_url: "/",
    scope: "/",
    display: "standalone",
    background_color: "#EDF2F1",
    theme_color: "#102A33",
    lang: "en",
    categories: ["productivity", "news", "utilities"],
    icons: [
      {
        src: "/icons/icon-192.png",
        sizes: "192x192",
        type: "image/png",
        purpose: "any",
      },
      {
        src: "/icons/icon-512.png",
        sizes: "512x512",
        type: "image/png",
        purpose: "any",
      },
      {
        src: "/icons/maskable-512.png",
        sizes: "512x512",
        type: "image/png",
        purpose: "maskable",
      },
    ],
  };
}
