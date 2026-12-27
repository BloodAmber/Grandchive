//go:build windows && cgo
#define COBJMACROS
#include <windows.h>
#include <shobjidl.h>
#include <shellapi.h>

// A delete must be routed to the recycle bin. Reject shell fallback to a
// permanent delete, including the retry after a full/disabled recycle bin.
typedef struct { IFileOperationProgressSink iface; LONG refs; int probe,seen; HRESULT result; } Sink;
typedef IFileOperationProgressSink ISink;
static ULONG STDMETHODCALLTYPE addref(ISink *s){return InterlockedIncrement(&((Sink*)s)->refs);}
static ULONG STDMETHODCALLTYPE release(ISink *s){return InterlockedDecrement(&((Sink*)s)->refs);}
static HRESULT STDMETHODCALLTYPE query(ISink *s,REFIID iid,void **out){
 if(!out)return E_POINTER;
 *out=NULL;
 if(!IsEqualIID(iid,&IID_IUnknown)&&!IsEqualIID(iid,&IID_IFileOperationProgressSink))return E_NOINTERFACE;
 *out=s;addref(s);return S_OK;
}
static HRESULT STDMETHODCALLTYPE noop(ISink *s){return S_OK;}
static HRESULT STDMETHODCALLTYPE finish(ISink *s,HRESULT hr){return S_OK;}
static HRESULT STDMETHODCALLTYPE progress(ISink *s,UINT a,UINT b){return S_OK;}
static HRESULT STDMETHODCALLTYPE preDelete(ISink *s,DWORD flags,IShellItem *item){
 Sink *sink=(Sink*)s;
 if(!(flags&TSF_DELETE_RECYCLE_IF_POSSIBLE))return E_ABORT;
 sink->seen=1;
 return sink->probe?E_ABORT:S_OK;
}
static HRESULT STDMETHODCALLTYPE postDelete(ISink *s,DWORD flags,IShellItem *item,HRESULT hr,IShellItem *dest){
 ((Sink*)s)->result=hr;
 return S_OK;
}
static HRESULT STDMETHODCALLTYPE preRename(ISink*s,DWORD f,IShellItem*i,LPCWSTR n){return E_ABORT;}
static HRESULT STDMETHODCALLTYPE postRename(ISink*s,DWORD f,IShellItem*i,LPCWSTR n,HRESULT h,IShellItem*d){return S_OK;}
static HRESULT STDMETHODCALLTYPE preTransfer(ISink*s,DWORD f,IShellItem*i,IShellItem*d,LPCWSTR n){return E_ABORT;}
static HRESULT STDMETHODCALLTYPE postTransfer(ISink*s,DWORD f,IShellItem*i,IShellItem*d,LPCWSTR n,HRESULT h,IShellItem*r){return S_OK;}
static HRESULT STDMETHODCALLTYPE postNew(ISink*s,DWORD f,IShellItem*d,LPCWSTR n,LPCWSTR t,DWORD a,HRESULT h,IShellItem*r){return S_OK;}
static IFileOperationProgressSinkVtbl vtable={
 query,addref,release,noop,finish,preRename,postRename,preTransfer,postTransfer,
 preTransfer,postTransfer,preDelete,postDelete,preRename,postNew,progress,noop,noop,noop
};
HRESULT recycle(const WCHAR *path,int probe){
 HRESULT hr=CoInitializeEx(NULL,COINIT_APARTMENTTHREADED|COINIT_DISABLE_OLE1DDE);
 if(FAILED(hr))return hr;
 IFileOperation *op=NULL; IShellItem *item=NULL;
 Sink sink={{&vtable},1,probe,0,E_ABORT};
 BOOL abort=TRUE;
 hr=CoCreateInstance(&CLSID_FileOperation,NULL,CLSCTX_INPROC_SERVER,&IID_IFileOperation,(void**)&op);
 if(SUCCEEDED(hr))hr=SHCreateItemFromParsingName(path,NULL,&IID_IShellItem,(void**)&item);
 if(SUCCEEDED(hr))hr=IFileOperation_SetOperationFlags(op,FOFX_RECYCLEONDELETE|FOFX_EARLYFAILURE|FOFX_NOCOPYHOOKS|FOF_ALLOWUNDO|FOF_SILENT|FOF_NOCONFIRMATION|FOF_NOERRORUI|FOF_NO_CONNECTED_ELEMENTS);
 if(SUCCEEDED(hr))hr=IFileOperation_DeleteItem(op,item,&sink.iface);
 if(SUCCEEDED(hr))hr=IFileOperation_PerformOperations(op);
 if(SUCCEEDED(hr))hr=IFileOperation_GetAnyOperationsAborted(op,&abort);
 if(SUCCEEDED(hr))hr=(abort||!sink.seen)?E_ABORT:sink.result;
 if(item)IShellItem_Release(item);
 if(op)IFileOperation_Release(op);
 CoUninitialize();
 if(probe&&sink.seen)return S_FALSE;
 // Shell returns COPYENGINE_S_DONT_PROCESS_CHILDREN for recycling an
 // entire folder as a unit. Only report success if it actually moved.
 if(!probe && SUCCEEDED(hr)){
  if(GetFileAttributesW(path)!=INVALID_FILE_ATTRIBUTES)return E_FAIL;
  DWORD error=GetLastError();
  if(error==ERROR_FILE_NOT_FOUND||error==ERROR_PATH_NOT_FOUND)return S_OK;
  return HRESULT_FROM_WIN32(error);
 }
 return hr;
}

HRESULT pickFolder(WCHAR **out){
 HRESULT hr=CoInitializeEx(NULL,COINIT_APARTMENTTHREADED|COINIT_DISABLE_OLE1DDE);
 if(FAILED(hr))return hr;
 IFileOpenDialog *dlg=NULL;IShellItem *item=NULL;
 hr=CoCreateInstance(&CLSID_FileOpenDialog,NULL,CLSCTX_INPROC_SERVER,&IID_IFileOpenDialog,(void**)&dlg);
 if(SUCCEEDED(hr))hr=IFileOpenDialog_SetOptions(dlg,FOS_PICKFOLDERS|FOS_FORCEFILESYSTEM|FOS_PATHMUSTEXIST|FOS_DONTADDTORECENT|FOS_NOCHANGEDIR);
 if(SUCCEEDED(hr))hr=IFileOpenDialog_SetTitle(dlg,L"WeKnora \x00b7 \x9009\x62e9\x53cc\x5411\x540c\x6b65\x76ee\x5f55");
 if(SUCCEEDED(hr))hr=IFileOpenDialog_Show(dlg,NULL);
 if(SUCCEEDED(hr))hr=IFileOpenDialog_GetResult(dlg,&item);
 if(SUCCEEDED(hr))hr=IShellItem_GetDisplayName(item,SIGDN_FILESYSPATH,out);
 if(item)IShellItem_Release(item);
 if(dlg)IFileOpenDialog_Release(dlg);
 CoUninitialize();
 return hr;
}
