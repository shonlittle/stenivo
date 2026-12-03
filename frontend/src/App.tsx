import { Navigate, Route, Routes } from 'react-router'

import { AppShell } from './components/AppShell'
import { MeetingPage } from './pages/MeetingPage'
import { NewMeetingPage } from './pages/NewMeetingPage'
import { Placeholder } from './pages/Placeholder'

export function App() {
  return (
    <Routes>
      <Route element={<AppShell />}>
        <Route index element={<Navigate to="/meetings/new" replace />} />
        <Route path="meetings/new" element={<NewMeetingPage />} />
        <Route path="meetings/:id/live" element={<MeetingPage />} />
        <Route path="meetings/:id" element={<MeetingPage />} />
        <Route
          path="meetings"
          element={
            <Placeholder
              title="Meeting History"
              description="Search, sort and reopen past meetings."
              milestone="M7"
            />
          }
        />
        <Route
          path="templates"
          element={
            <Placeholder
              title="Templates"
              description="Meeting templates shape what Stenivo extracts. General is the default."
              milestone="M7"
            />
          }
        />
        <Route
          path="settings"
          element={
            <Placeholder
              title="Settings"
              description="Audio devices, providers, models, credentials, retention and theme."
              milestone="M7"
            />
          }
        />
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
