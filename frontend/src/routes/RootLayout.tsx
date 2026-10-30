import { Outlet } from 'react-router'
import PhoneFrame from '../components/ui/PhoneFrame.tsx'

function RootLayout() {
  return (
    <PhoneFrame>
      <Outlet />
    </PhoneFrame>
  )
}

export default RootLayout
