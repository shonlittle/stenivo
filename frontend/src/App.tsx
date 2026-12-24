import { Navigate, Route, Routes } from 'react-router'

import { AppShell } from './components/AppShell'
import { ActionItemsPage } from './pages/ActionItemsPage'
import { AskPage } from './pages/AskPage'
import { HistoryPage } from './pages/HistoryPage'
import { ImportPage } from './pages/ImportPage'
import { MeetingPage } from './pages/MeetingPage'
import { NewMeetingPage } from './pages/NewMeetingPage'
import { Placeholder } from './pages/Placeholder'
import { SettingsPage } from './pages/SettingsPage'
import { TemplatesPage } from './pages/TemplatesPage'
import { TopicPage } from './pages/TopicPage'
import { TopicsPage } from './pages/TopicsPage'

export function App() {
  return (
    <Routes>
      <Route element={<AppShell />}>
        <Route index element={<Navigate to="/meetings/new" replace />} />
        <Route path="meetings/new" element={<NewMeetingPage />} />
        <Route path="meetings/import" element={<ImportPage />} />
        <Route path="meetings/:id/live" element={<MeetingPage />} />
        <Route path="meetings/:id" element={<MeetingPage />} />
        <Route path="meetings" element={<HistoryPage />} />
        <Route path="action-items" element={<ActionItemsPage />} />
        <Route path="topics/:id" element={<TopicPage />} />
        <Route path="topics" element={<TopicsPage />} />
        <Route path="ask/:threadId" element={<AskPage />} />
        <Route path="ask" element={<AskPage />} />
        <Route path="templates" element={<TemplatesPage />} />
        <Route path="settings" element={<SettingsPage />} />
        <Route
          path="*"
          element={
            <Placeholder title="Not found" description="That page does not exist." milestone="—" />
          }
        />
      </Route>
    </Routes>
  )
}
