interface DisclaimerProps {
  compact?: boolean;
}

export function Disclaimer({ compact = false }: DisclaimerProps) {
  return (
    <aside className={`disclaimer${compact ? " compact" : ""}`} aria-label="使用声明">
      <strong>声明</strong>
      <p>
        本项目仅用于研究学习等非商业用途，与雨课堂官方无任何关联，与相关方无任何利益关系。本项目非刷课、代签等性质的平台，请遵守学校规定及平台服务协议，
        使用者自行承担相关风险。
      </p>
    </aside>
  );
}
