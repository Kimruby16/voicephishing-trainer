import { createBrowserRouter } from 'react-router'
import RootLayout from './RootLayout.tsx'
import HomePage from './HomePage.tsx'

export const router = createBrowserRouter([
  {
    element: <RootLayout />,
    children: [{ path: '/', element: <HomePage /> }],
  },
])
