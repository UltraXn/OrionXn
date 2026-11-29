'use client';

import dynamic from 'next/dynamic';

const ActivityApp = dynamic(() => import('../App'), { ssr: false });

export default function Page() {
  return <ActivityApp />;
}
