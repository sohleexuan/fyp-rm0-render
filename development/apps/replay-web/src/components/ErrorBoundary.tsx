import { Component } from 'react';
import type { ReactNode } from 'react';

export class ErrorBoundary extends Component<{children: ReactNode}, {failed: boolean}> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() { return this.state.failed ? <main className="page-boundary"><h1>The workspace could not be displayed</h1><p>Reload to return to the saved-result catalog.</p><button className="button" onClick={() => window.location.reload()}>Reload workspace</button></main> : this.props.children; }
}
