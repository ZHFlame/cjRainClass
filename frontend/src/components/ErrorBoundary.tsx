import { Component, type ErrorInfo, type ReactNode } from "react";

interface Props {
  children: ReactNode;
}

interface State {
  error: Error | null;
}

export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("页面渲染异常", error, info);
  }

  render() {
    if (!this.state.error) return this.props.children;
    return (
      <div className="boot-screen error-screen">
        <div className="card error-card">
          <h1>页面暂时无法显示</h1>
          <p className="muted">
            可能是课堂数据格式异常。刷新页面通常可以恢复；如果仍然出现，请把下面的信息发给开发者。
          </p>
          <pre className="error-detail">{this.state.error.message}</pre>
          <div className="error-actions">
            <button className="btn btn-primary" onClick={() => window.location.reload()}>
              刷新页面
            </button>
            <button
              className="btn btn-ghost"
              onClick={() => {
                this.setState({ error: null });
                window.location.href = "/";
              }}
            >
              返回仪表盘
            </button>
          </div>
        </div>
      </div>
    );
  }
}
