// 서버 대신 쓸 가짜 데이터

const gallery = document.getElementById("gallery");
const moreBtn = document.getElementById("more");
let page = 0;

function loadPhotos() {
    page = page + 1;
    fetch("/api/photos?page="+page)
    .then(response => {
	    if (!response.ok) {
		    throw new Error("사진 요청 실패");
      }
	    return response.json();
    })
		.then(photos => {
			showPhotos(photos);
		})
		.catch(error => {
			alert("사진을 불러오지 못함");
		});
}

moreBtn.addEventListener("click", loadPhotos);   // 더 보기를 누르면 실행
loadPhotos();                                    // 처음 열었을 때도 한 번 실행

// 사진 목록을 받아 화면에 붙임
function showPhotos(photos) {
    let html = "";
    photos.forEach(photo => {
	html += `
		<div class="col-4 mb-3">
    			<img src="${photo.img}" class="img-fluid">
    			<p>${photo.title}</p>
		</div>`;
   	 });
    gallery.insertAdjacentHTML("beforeend", html);
}
