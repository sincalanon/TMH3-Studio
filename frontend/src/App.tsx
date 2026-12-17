import { createBrowserRouter, RouterProvider } from "react-router-dom";
import { AppShell } from "@/components/layout/AppShell";
import { DashboardPage } from "@/features/dashboard/DashboardPage";
import { ImagePage } from "@/features/image/ImagePage";
import { LibraryPage } from "@/features/library/LibraryPage";
import { QueuePage } from "@/features/queue/QueuePage";
import { SettingsPage } from "@/features/settings/SettingsPage";
import { SetupWizard } from "@/features/setup/SetupWizard";
import { SwapPage } from "@/features/swap/SwapPage";
import { VideoPage } from "@/features/video/VideoPage";

const router = createBrowserRouter([
  {
    path: "/",
    element: <AppShell />,
    children: [
      { index: true, element: <DashboardPage /> },
      { path: "image", element: <ImagePage /> },
      { path: "video", element: <VideoPage /> },
      { path: "swap", element: <SwapPage /> },
      { path: "queue", element: <QueuePage /> },
      { path: "library", element: <LibraryPage /> },
      { path: "settings", element: <SettingsPage /> },
      { path: "setup", element: <SetupWizard /> },
    ],
  },
]);

export default function App() {
  return <RouterProvider router={router} />;
}
