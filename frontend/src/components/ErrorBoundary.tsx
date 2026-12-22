// 错误兜底：组件渲染出错时显示原因和重试，不让整页白屏。
// 三层：整个应用（main.tsx）、每个页面（App.tsx）、看板的每张图（pages/Board.tsx、board/Chart.tsx）。
import { useQueryClient } from "@tanstack/react-query";
import { Component, type ErrorInfo, type ReactNode } from "react";
import { useLocation } from "react-router-dom";
import { ChunkError } from "../lib/lazyPage";

interface Props {
  children: ReactNode;
  /** 出错的是什么，写进提示里，如“财务筛选” */
  label: string;
  /** 变了就清除错误重新渲染：换页面、换数据 */
  resetKey?: unknown;
  /** 重试前要做的事，如丢掉坏的缓存数据 */
  onRetry?: () => void;
  /** 外壳本身出错时没有导航可用，只能重新加载 */
  reload?: boolean;
}

interface State {
  error: Error | null;
  key: unknown;
}

export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null, key: this.props.resetKey };

  static getDerivedStateFromError(e: unknown): Partial<State> {
    return { error: e instanceof Error ? e : new Error(String(e)) };
  }

  static getDerivedStateFromProps(p: Props, s: State): Partial<State> | null {
    return Object.is(p.resetKey, s.key) ? null : { error: null, key: p.resetKey };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error(`${this.props.label}出错`, error, info.componentStack);
  }

  /** 外壳出错或页面脚本没加载到时，只有整页重新加载才有用 */
  private needsReload() {
    return !!this.props.reload || this.state.error instanceof ChunkError;
  }

  retry = () => {
    if (this.needsReload()) {
      window.location.reload();
      return;
    }
    this.props.onRetry?.();
    this.setState({ error: null });
  };

  render() {
    const { error } = this.state;
    if (!error) return this.props.children;
    return (
      <div className="banner err crash" role="alert">
        <b>{this.props.label}显示出错</b>
        <span>原因：<code>{error.message || error.name}</code></span>
        <span className="sp">
          <button onClick={this.retry}>{this.needsReload() ? "重新加载" : "重试"}</button>
        </span>
      </div>
    );
  }
}

/** 页面级兜底：导航照常可用；换页面自动清除；重试时丢掉这一页缓存的数据重新取。 */
export function PageBoundary({ label, children }: { label: string; children: ReactNode }) {
  const loc = useLocation();
  const qc = useQueryClient();
  return (
    <ErrorBoundary
      label={label}
      resetKey={loc.pathname + loc.search}
      onRetry={() => {
        // 出错的页面已经卸载，它的查询没有观察者；外壳还在用的查询只标记过期
        qc.removeQueries({ type: "inactive" });
        void qc.invalidateQueries();
      }}
    >
      {children}
    </ErrorBoundary>
  );
}
