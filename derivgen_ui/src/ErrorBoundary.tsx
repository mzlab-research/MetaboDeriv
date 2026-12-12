import { Component, type ErrorInfo, type ReactNode } from "react";

type Props = { children: ReactNode };
type State = { error: Error | null };

export default class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("Interface rendering error:", error, info);
  }

  render() {
    if (!this.state.error) return this.props.children;

    return (
      <main role="alert" style={{ maxWidth: 720, margin: "80px auto", padding: 24, fontFamily: "sans-serif" }}>
        <h1>The interface could not be displayed</h1>
        <p>Your files and saved identification results have not been deleted. Reload the interface to continue.</p>
        <pre style={{ whiteSpace: "pre-wrap", color: "#b42318" }}>{this.state.error.message}</pre>
        <button className="button-primary" onClick={() => window.location.reload()}>Reload interface</button>
      </main>
    );
  }
}
