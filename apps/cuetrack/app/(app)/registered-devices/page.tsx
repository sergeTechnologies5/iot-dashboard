'use client';

import { useStore } from '@/context/Store';
import { RegisteredDevices } from '@/components/RegisteredDevices';
import { OtaPanel } from '@/components/OtaPanel';

/** Super Admin: controllers that registered themselves — assign to tables, re-register, clean up. */
export default function DevicesPage() {
  const { user } = useStore();
  return (
    <div className="dbg-page">
      <header className="page-head">
        <div>
          <h1>Devices</h1>
          <p className="faint">Table controllers register themselves on first boot. Assign each one to a table, or clean up controllers that never registered.</p>
        </div>
      </header>
      {user?.role === 'SUPER_ADMIN' ? <><RegisteredDevices /><OtaPanel /></> : <div className="dbg-verdict warn">Only Super Admins can manage devices.</div>}
    </div>
  );
}
