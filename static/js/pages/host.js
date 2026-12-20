// ========================= 页面内检索跳转 =========================

// 列表页读取的状态缓存键（与 /pathogens 页面共用）
const PATHOGEN_CACHE_KEY = "pathogen_cache";

/**
 * 跳转到 /pathogens 列表页，并把检索条件写入 sessionStorage。
 * 条件由列表页以 POST /search 执行，URL 不携带参数。
 * @param {Array<object>} searchConditions 检索条件
 */
function goToPathogenList(searchConditions) {
  try {
    sessionStorage.setItem(
      PATHOGEN_CACHE_KEY,
      JSON.stringify({ searchConditions, filterConditions: [], page: 1 }),
    );
  } catch (e) {
    console.warn(e);
  }
  window.location.href = "/pathogens";
}

/**
 * 从元素上读取宿主过滤条件（服务端渲染的 data-host-op / data-host-value）
 * @param {HTMLElement} el
 * @returns {object|null} 条件或 null
 */
function readHostCondition(el) {
  const value = el.dataset.hostValue;
  if (!value) return null;
  return {
    field: "host_common_name",
    op: el.dataset.hostOp || "=",
    value: value,
  };
}

/**
 * 按物种名模糊检索（genome_name LIKE），可叠加宿主与人畜共患过滤
 * @param {string} genomeName genome_name 匹配关键词
 * @param {string} [zoonosis] "1" 表示仅人畜共患菌株
 * @param {HTMLElement} [sourceEl] 携带宿主条件的元素
 * @returns {Array<object>} 检索条件
 */
function buildSpeciesConditions(genomeName, zoonosis, sourceEl) {
  const conditions = [
    { field: "genome_name", op: "like", value: `%${genomeName}%` },
  ];

  const hostCondition = sourceEl ? readHostCondition(sourceEl) : null;
  if (hostCondition) conditions.push(hostCondition);

  if (zoonosis) {
    conditions.push({ field: "zoonosis", op: "=", value: Number(zoonosis) });
  }
  return conditions;
}

// ========================= 点击绑定 =========================

document.addEventListener("DOMContentLoaded", () => {
  document.addEventListener("click", (event) => {
    // 物种行：按 genome_name LIKE 检索（限定当前宿主）
    const speciesTrigger = event.target.closest("a[data-search-genome]");
    if (speciesTrigger) {
      event.preventDefault();
      goToPathogenList(
        buildSpeciesConditions(
          speciesTrigger.dataset.searchGenome,
          speciesTrigger.dataset.hostZoonosis,
          speciesTrigger,
        ),
      );
      return;
    }

    // 宿主链接：按 host_common_name 检索
    // 选择器限定 a 标签，避免地图容器（同样带 data-host-value）被误点
    const hostTrigger = event.target.closest("a[data-host-value]");
    if (hostTrigger) {
      event.preventDefault();
      const conditions = [readHostCondition(hostTrigger)];
      if (hostTrigger.dataset.hostZoonosis) {
        conditions.push({
          field: "zoonosis",
          op: "=",
          value: Number(hostTrigger.dataset.hostZoonosis),
        });
      }
      goToPathogenList(conditions);
    }
  });
});

// ========================= 地理分布地图 =========================

// world GeoJSON（与首页地图同一数据源）
const WORLD_MAP_URL =
  "https://cdn.jsdelivr.net/npm/echarts@4.9.0/map/json/world.json";

const STATS_ENDPOINT = "/stats";

// 库中隔离国家写法 → GeoJSON 中的国家名
const COUNTRY_NAME_FIX = {
  USA: "United States",
  US: "United States",
  UK: "United Kingdom",
  "Russian Federation": "Russia",
  "Viet Nam": "Vietnam",
  Korea: "South Korea",
  Czechia: "Czech Rep.",
  "Republic of Korea": "South Korea",
};

/**
 * 调用 /stats 统计接口
 * @param {object} body 请求体
 * @returns {Promise<Array<{name:string, value:number}>>}
 */
function postStats(body) {
  return fetch(STATS_ENDPOINT, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  })
    .then((res) => res.json())
    .then((res) => {
      if (!res || res.code !== 200) {
        throw new Error(
          res && res.error ? res.error : "Statistics endpoint returned an error",
        );
      }
      return res.data || [];
    });
}

/**
 * 逐档计算色块：按分位数切档，使每个色阶覆盖的国家数量接近，
 * 避免单个极值独占最深色而其余国家全挤在最浅色（与首页地图一致）
 * @param {number[]} values 各国家数值
 * @returns {Array<object>} ECharts piecewise visualMap 的 pieces
 */
function buildQuantilePieces(values) {
  const positives = values
    .filter((v) => typeof v === "number" && v > 0)
    .sort((a, b) => a - b);
  const quantile = (p) => {
    if (!positives.length) return 0;
    const idx = Math.min(
      positives.length - 1,
      Math.max(0, Math.round(p * (positives.length - 1))),
    );
    return positives[idx];
  };
  const cuts = Array.from(
    new Set([0.2, 0.4, 0.6, 0.8].map(quantile).filter((v) => v > 0)),
  ).sort((a, b) => a - b);

  // 色阶：浅灰蓝 → 中深板岩（明暗跨度已压缩，不再延伸到近黑）
  const mix = (a, b, t) =>
    a.map((v, i) => Math.round(v + (b[i] - v) * t));
  const toHex = (rgb) =>
    "#" + rgb.map((v) => v.toString(16).padStart(2, "0")).join("");
  const light = [0xdf, 0xe5, 0xec];
  const dark = [0x4a, 0x59, 0x6e];
  const binCount = cuts.length + 1;
  const colors = Array.from({ length: binCount }, (_, i) =>
    toHex(mix(light, dark, binCount === 1 ? 1 : i / (binCount - 1))),
  );

  // 每档一个色块（gt/lte：不含下界、含上界，相邻档不重叠）
  const pieces = [];
  let lower = 0;
  cuts.forEach((cut, i) => {
    pieces.push({ gt: lower, lte: cut, color: colors[i] });
    lower = cut;
  });
  pieces.push({ gt: lower, color: colors[cuts.length] });
  return pieces;
}

/**
 * 渲染宿主页的世界地图：该宿主在各国的菌株数
 * 容器不存在（如 /host 总览页）或 ECharts 未加载时直接跳过
 */
function initHostMap() {
  const mapEl = document.getElementById("map");
  if (!mapEl) return;

  if (typeof echarts === "undefined") {
    mapEl.innerHTML =
      '<p class="host-note">Map library failed to load.</p>';
    return;
  }

  const hostCondition = readHostCondition(mapEl);
  if (!hostCondition) return;

  const chart = echarts.init(mapEl);

  fetch(WORLD_MAP_URL)
    .then((res) => res.json())
    .then((worldJson) => {
      echarts.registerMap("world", worldJson);
      return postStats({
        main_table: "pathogen",
        group_field: "isolation_country",
        conditions: [hostCondition],
      });
    })
    .then((rows) => {
      if (!rows.length) {
        mapEl.innerHTML =
          '<p class="host-note">No isolation country records for this host.</p>';
        return;
      }

      const data = rows.map((row) => ({
        name: COUNTRY_NAME_FIX[row.name] || row.name,
        value: row.value,
      }));

      chart.setOption({
        tooltip: {
          trigger: "item",
          formatter: (p) => {
            const v = p.value;
            return `${p.name}<br/>Strains: ${v == null || isNaN(v) ? "No data" : v}`;
          },
        },
        visualMap: {
          type: "piecewise",
          right: 4,
          top: "middle",
          itemWidth: 12,
          itemHeight: 9,
          itemGap: 3,
          textStyle: {
            color: "#6b7280",
            fontFamily: "JetBrains Mono, monospace",
            fontSize: 9,
          },
          pieces: buildQuantilePieces(data.map((d) => d.value)),
        },
        series: [
          {
            type: "map",
            map: "world",
            roam: false,   // 地图完全静态：关闭拖动与缩放
            zoom: 1.15,
            emphasis: {
              label: { show: true, color: "#1a2332", fontFamily: "Inter, sans-serif" },
              itemStyle: { areaColor: "#8b2e2e" },
            },
            itemStyle: {
              areaColor: "#f2f3f5",
              borderColor: "#d9dee5",
              borderWidth: 0.5,
            },
            data: data,
          },
        ],
      });

      window.addEventListener("resize", () => chart.resize());
    })
    .catch((err) => {
      console.error("Failed to load host map:", err);
      mapEl.innerHTML =
        '<p class="host-note">Map failed to load: ' +
        String(err.message || err) +
        "</p>";
    });
}

document.addEventListener("DOMContentLoaded", () => {
  initHostMap();
});
