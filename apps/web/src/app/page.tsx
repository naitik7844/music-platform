import { HomeScreen } from "@music-platform/features";

const apiBaseUrl = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";

export default function HomePage() {
  return <HomeScreen apiBaseUrl={apiBaseUrl} />;
}
