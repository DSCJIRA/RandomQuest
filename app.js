
const $ = (id) => document.getElementById(id);

const userIdKey = "rq_user_id";
let userId = localStorage.getItem(userIdKey);

if (!userId) {
  userId = crypto.randomUUID();
  localStorage.setItem(userIdKey, userId);
}

let groupCode = localStorage.getItem("rq_group_code");
let inviteUrl = "";
let countdownTimer = null;
let drawExpiresAt = 0;

async function api(url, method = "GET", body = null, adminToken = null) {
  const options = {
    method,
    headers: {}
  };

  if (body) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }

  if (adminToken) {
    options.headers["X-Admin-Token"] = adminToken;
  }

  const response = await fetch(url, options);
  const data = await response.json();

  if (!response.ok) {
    throw new Error(data.detail || "요청에 실패했습니다.");
  }

  return data;
}

function showGroup(data) {
  groupCode = data.group_code;
  localStorage.setItem("rq_group_code", groupCode);

  $("groupTitle").textContent = data.group_name;
  $("groupCode").textContent = `그룹 코드: ${groupCode}`;

  $("createSection").classList.add("hidden");
  $("groupSection").classList.remove("hidden");
  $("historySection").classList.remove("hidden");

  loadHistory();
}

async function createGroup() {
  try {
    const name = $("groupName").value.trim();

    if (!name) {
      alert("그룹 이름을 입력해 주세요.");
      return;
    }

    const data = await api("/api/groups", "POST", {
      group_name: name
    });

    inviteUrl = new URL(data.invite_url, location.origin).href;

    await joinByToken(data.invite_url.split("/").pop());
    await $("shareBtn").click();
  } catch (error) {
    alert(error.message);
  }
}

async function joinByToken(token) {
  const nickname = localStorage.getItem("rq_nickname")
    || prompt("사용할 닉네임을 입력해 주세요.")
    || "참가자";

  localStorage.setItem("rq_nickname", nickname);

  const data = await api(`/api/join/${encodeURIComponent(token)}`, "POST", {
    user_id: userId,
    nickname
  });

  showGroup(data);
}

async function drawMissions() {
  try {
    $("drawBtn").disabled = true;
    $("message").textContent = "미션을 추첨하고 있어요.";

    const data = await api("/api/draw", "POST", {
      group_code: groupCode,
      user_id: userId,
      nickname: localStorage.getItem("rq_nickname") || "참가자"
    });

    $("choice1").textContent = data.first.name;
    $("choice2").textContent = data.second.name;

    $("choices").classList.remove("hidden");
    drawExpiresAt = Date.now() + data.expires_in * 1000;

    updateCountdown();
    countdownTimer = setInterval(updateCountdown, 1000);
    $("message").textContent = "둘 중 하나를 선택해 주세요.";
  } catch (error) {
    $("message").textContent = error.message;
  } finally {
    $("drawBtn").disabled = false;
  }
}

function updateCountdown() {
  const remaining = Math.max(
    0,
    Math.ceil((drawExpiresAt - Date.now()) / 1000)
  );

  $("countdown").textContent = `선택 가능 시간: ${remaining}초`;

  if (remaining <= 0) {
    clearInterval(countdownTimer);
    $("choices").classList.add("hidden");
    $("message").textContent = "시간이 만료됐어요. 다시 뽑아 주세요.";
  }
}

async function chooseMission(choice) {
  try {
    $("choice1").disabled = true;
    $("choice2").disabled = true;

    const data = await api("/api/choose", "POST", {
      group_code: groupCode,
      user_id: userId,
      choice
    });

    clearInterval(countdownTimer);
    $("choices").classList.add("hidden");
    $("message").textContent =
      `미션 확정! ${data.mission.name}`;

    await loadHistory();
  } catch (error) {
    $("message").textContent = error.message;
  } finally {
    $("choice1").disabled = false;
    $("choice2").disabled = false;
  }
}

async function loadHistory() {
  if (!groupCode) return;

  try {
    const data = await api(`/api/history/${encodeURIComponent(groupCode)}`);

    $("historyList").replaceChildren();

    if (data.missions.length === 0) {
      $("historyList").textContent = "아직 확정된 미션이 없습니다.";
      return;
    }

    data.missions.forEach((mission) => {
      const item = document.createElement("div");
      item.className = "history-item";

      const name = document.createElement("strong");
      name.textContent = mission.name;

      const owner = document.createElement("div");
      owner.className = "muted";
      owner.textContent = `선택한 사람: ${mission.nickname}`;

      item.append(name, owner);
      $("historyList").appendChild(item);
    });
  } catch (error) {
    $("historyList").textContent = error.message;
  }
}

async function copyInvite() {
  if (!inviteUrl) {
    alert("초대 링크를 다시 만들어 주세요.");
    return;
  }

  await navigator.clipboard.writeText(inviteUrl);
  alert("초대 링크를 복사했어요!");
}

async function initialize() {
  const pathParts = location.pathname.split("/");
  const token = pathParts[1] === "join" ? pathParts[2] : null;

  if (token) {
    try {
      await joinByToken(token);
      return;
    } catch (error) {
      alert(error.message);
    }
  }

  if (groupCode) {
    try {
      const history = await api(`/api/history/${encodeURIComponent(groupCode)}`);
      showGroup({
        group_code: groupCode,
        group_name: history.group_name
      });
      return;
    } catch {
      localStorage.removeItem("rq_group_code");
      groupCode = null;
    }
  }

  $("createSection").classList.remove("hidden");
}

$("createBtn").addEventListener("click", createGroup);
$("drawBtn").addEventListener("click", drawMissions);
$("choice1").addEventListener("click", () => chooseMission(1));
$("choice2").addEventListener("click", () => chooseMission(2));
$("shareBtn").addEventListener("click", copyInvite);
$("refreshBtn").addEventListener("click", loadHistory);
$("resetBtn").addEventListener("click", resetGroup);

initialize();
async function resetGroup() {
  if (!confirm(
    "정말 초기화할까요?\n확정된 미션과 진행 중인 추첨이 모두 삭제됩니다."
  )) {
    return;
  }

  const adminToken = prompt("관리자 비밀번호를 입력하세요.");

  if (!adminToken) return;

  try {
    await api(
      `/api/reset/${encodeURIComponent(groupCode)}`,
      "POST",
      null,
      adminToken
    );

    $("message").textContent = "미션 기록이 초기화되었습니다.";

    $("choices").classList.add("hidden");

    await loadHistory();

    alert("초기화가 완료되었습니다.");
  } catch (error) {
    alert(error.message);
  }
}