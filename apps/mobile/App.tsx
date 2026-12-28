import { createApiClient, type HealthResponse } from "@music-platform/api-client";
import { colors } from "@music-platform/design-tokens";
import { StatusBar } from "expo-status-bar";
import { useEffect, useState } from "react";
import {
  Platform,
  SafeAreaView,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from "react-native";

const apiBaseUrl = process.env.EXPO_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";

type ConnectionState =
  | { status: "checking" }
  | { status: "online"; health: HealthResponse }
  | { status: "offline" };

const serif = Platform.select({ ios: "Georgia", android: "serif", default: "serif" });
const mono = Platform.select({ ios: "Menlo", android: "monospace", default: "monospace" });

export default function App() {
  const [connection, setConnection] = useState<ConnectionState>({ status: "checking" });

  useEffect(() => {
    const controller = new AbortController();
    const client = createApiClient({ baseUrl: apiBaseUrl });

    client
      .health(controller.signal)
      .then((health) => {
        if (!controller.signal.aborted) {
          setConnection({ status: "online", health });
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setConnection({ status: "offline" });
        }
      });

    return () => controller.abort();
  }, []);

  const statusLabel =
    connection.status === "online"
      ? "API online"
      : connection.status === "offline"
        ? "API offline"
        : "Checking API";
  const statusDetail =
    connection.status === "online"
      ? `FastAPI · ${connection.health.environment} · v${connection.health.version}`
      : connection.status === "offline"
        ? "Start the backend and set EXPO_PUBLIC_API_URL to connect."
        : "Looking for the FastAPI service…";

  return (
    <SafeAreaView style={styles.safeArea}>
      <StatusBar style="light" />
      <ScrollView contentContainerStyle={styles.scrollContent}>
        <View style={styles.eyebrowRow}>
          <View style={styles.eyebrowRule} />
          <Text style={styles.eyebrow}>Open-licensed music · Phase 01</Text>
        </View>

        <Text style={styles.title}>
          A listening room for music that <Text style={styles.titleAccent}>belongs to everyone.</Text>
        </Text>

        <Text style={styles.body}>
          Music Platform is an open-source streaming service for Creative Commons and
          public-domain music. Clear licences, full attribution, and a player built for every
          screen.
        </Text>

        <View style={styles.card}>
          <View style={styles.cardHeader}>
            <Text style={styles.cardLabel}>Service status</Text>
            <View style={styles.statusRow}>
              <View
                style={[
                  styles.statusDot,
                  connection.status === "online" && styles.statusDotOnline,
                  connection.status === "offline" && styles.statusDotOffline,
                ]}
              />
              <Text style={styles.statusLabel}>{statusLabel}</Text>
            </View>
          </View>
          <Text style={styles.cardTitle}>
            {connection.status === "online" ? "Connected" : statusLabel}
          </Text>
          <Text style={styles.cardBody}>{statusDetail}</Text>
        </View>

        <View style={styles.note}>
          <Text style={styles.noteLabel}>What ships here</Text>
          <Text style={styles.noteBody}>
            The listener app arrives with native playback, background controls, playlists, and
            licence-gated offline downloads. This build is the Phase 01 foundation shell.
          </Text>
        </View>

        <Text style={styles.footer}>MIT licensed · Built in the open</Text>
      </ScrollView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safeArea: {
    flex: 1,
    backgroundColor: colors.ink,
  },
  scrollContent: {
    paddingHorizontal: 24,
    paddingTop: 40,
    paddingBottom: 48,
  },
  eyebrowRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: 12,
  },
  eyebrowRule: {
    width: 28,
    height: 1,
    backgroundColor: colors.accent,
  },
  eyebrow: {
    color: colors.accent,
    fontFamily: mono,
    fontSize: 10,
    letterSpacing: 1.8,
    textTransform: "uppercase",
  },
  title: {
    marginTop: 24,
    color: colors.paper,
    fontFamily: serif,
    fontSize: 46,
    lineHeight: 48,
    letterSpacing: -1.6,
  },
  titleAccent: {
    color: colors.accent,
    fontStyle: "italic",
  },
  body: {
    marginTop: 22,
    color: colors.muted,
    fontSize: 16,
    lineHeight: 26,
  },
  card: {
    marginTop: 36,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: 24,
    backgroundColor: colors.surface,
    padding: 20,
  },
  cardHeader: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    gap: 12,
  },
  cardLabel: {
    color: colors.muted,
    fontFamily: mono,
    fontSize: 10,
    letterSpacing: 1.6,
    textTransform: "uppercase",
  },
  statusRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: 6,
  },
  statusDot: {
    width: 6,
    height: 6,
    borderRadius: 3,
    backgroundColor: colors.moon,
  },
  statusDotOnline: {
    backgroundColor: colors.sage,
  },
  statusDotOffline: {
    backgroundColor: colors.danger,
  },
  statusLabel: {
    color: colors.muted,
    fontFamily: mono,
    fontSize: 10,
    letterSpacing: 1.2,
    textTransform: "uppercase",
  },
  cardTitle: {
    marginTop: 18,
    color: colors.paper,
    fontFamily: serif,
    fontSize: 28,
    fontStyle: "italic",
  },
  cardBody: {
    marginTop: 8,
    color: colors.muted,
    fontSize: 14,
    lineHeight: 22,
  },
  note: {
    marginTop: 28,
    borderTopWidth: 1,
    borderTopColor: colors.line,
    paddingTop: 20,
  },
  noteLabel: {
    color: colors.moon,
    fontFamily: mono,
    fontSize: 10,
    letterSpacing: 1.6,
    textTransform: "uppercase",
  },
  noteBody: {
    marginTop: 10,
    color: colors.muted,
    fontSize: 14,
    lineHeight: 23,
  },
  footer: {
    marginTop: 40,
    color: colors.muted,
    fontFamily: mono,
    fontSize: 10,
    letterSpacing: 1.2,
    textTransform: "uppercase",
  },
});
