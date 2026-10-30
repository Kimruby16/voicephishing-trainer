import { createBrowserRouter } from 'react-router'
import HomePage from './HomePage.tsx'

export const router = createBrowserRouter([
  { path: '/', element: <HomePage /> },
])
