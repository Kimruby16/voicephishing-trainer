import { createBrowserRouter } from 'react-router'
import RootLayout from './RootLayout.tsx'
import TabLayout from './TabLayout.tsx'
import HomePage from './HomePage.tsx'
import WrongNotesPage from './WrongNotesPage.tsx'
import PreventionPage from './PreventionPage.tsx'
import SettingsPage from './SettingsPage.tsx'
import TrainingPage from './TrainingPage.tsx'
import WrongNoteDetailPage from './WrongNoteDetailPage.tsx'
import DevEvaluationPage from './DevEvaluationPage.tsx'
import FaqPage from './FaqPage.tsx'
import SettingsProfilePage from './SettingsProfilePage.tsx'
import SettingsPermissionsPage from './SettingsPermissionsPage.tsx'
import TutorialPage from './TutorialPage.tsx'

export const router = createBrowserRouter([
  {
    element: <RootLayout />,
    children: [
      {
        element: <TabLayout />,
        children: [
          { path: '/', element: <HomePage /> },
          { path: '/wrong-notes', element: <WrongNotesPage /> },
          { path: '/prevention', element: <PreventionPage /> },
          { path: '/settings', element: <SettingsPage /> },
        ],
      },
      { path: '/training', element: <TrainingPage /> },
      { path: '/wrong-notes/:id', element: <WrongNoteDetailPage /> },
      { path: '/wrong-notes/:id/dev', element: <DevEvaluationPage /> },
      { path: '/settings/faq', element: <FaqPage /> },
      { path: '/settings/profile', element: <SettingsProfilePage /> },
      { path: '/settings/permissions', element: <SettingsPermissionsPage /> },
      { path: '/tutorial', element: <TutorialPage /> },
    ],
  },
])
