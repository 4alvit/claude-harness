package android.view.accessibility;
import android.graphics.Rect; import android.os.Bundle; import java.util.*;
public class AccessibilityNodeInfo {
 public static final int FOCUS_INPUT=1,ACTION_SET_TEXT=2097152; public static final String ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE="text";
 public static class AccessibilityAction {public static final AccessibilityAction ACTION_SET_TEXT=new AccessibilityAction();}
 public static final List<AccessibilityNodeInfo> handles=new ArrayList<>();
 public static class State {public int id,window,actions,refreshes; public String pkg="com.example.app",cls="android.widget.EditText",resource="com.example.app:id/edit",text="old"; public boolean focused=true,editable=true,enabled=true,visible=true,password=false,refresh=true,supported=true,applied=true,throwAction; public Rect bounds=new Rect(10,10,100,100); public State focus; public List<State> children=new ArrayList<>(); public int fakeChildCount=-1; public Runnable onRefresh,onAction;}
 public final State s; public int recycles; public AccessibilityNodeInfo(State state){s=state;handles.add(this);} public static AccessibilityNodeInfo obtain(AccessibilityNodeInfo n){return new AccessibilityNodeInfo(n.s);}
 public int getChildCount(){return s.fakeChildCount>=0?s.fakeChildCount:s.children.size();} public AccessibilityNodeInfo getChild(int i){return i<s.children.size()&&s.children.get(i)!=null?new AccessibilityNodeInfo(s.children.get(i)):null;}
 public boolean refresh(){s.refreshes++;if(s.onRefresh!=null)s.onRefresh.run();return s.refresh;} public boolean isFocused(){return s.focused;} public boolean isEditable(){return s.editable;} public boolean isEnabled(){return s.enabled;} public boolean isVisibleToUser(){return s.visible;} public boolean isPassword(){return s.password;}
 public int getWindowId(){return s.window;} public CharSequence getPackageName(){return s.pkg;} public CharSequence getClassName(){return s.cls;} public String getViewIdResourceName(){return s.resource;} public CharSequence getText(){return s.text;}
 public void getBoundsInScreen(Rect b){b.left=s.bounds.left;b.top=s.bounds.top;b.right=s.bounds.right;b.bottom=s.bounds.bottom;} public List<AccessibilityAction> getActionList(){return s.supported?Arrays.asList(AccessibilityAction.ACTION_SET_TEXT):Collections.emptyList();}
 public AccessibilityNodeInfo findFocus(int kind){return s.focus==null?null:new AccessibilityNodeInfo(s.focus);} public boolean performAction(int action,Bundle args){s.actions++;if(s.onAction!=null)s.onAction.run();if(s.throwAction)throw new IllegalStateException("secret-text");s.text=args.value.toString();return s.applied;}
 public void recycle(){recycles++;if(recycles>1)throw new IllegalStateException("double recycle");} public boolean equals(Object n){return n instanceof AccessibilityNodeInfo&&((AccessibilityNodeInfo)n).s.id==s.id&&((AccessibilityNodeInfo)n).s.window==s.window;} public int hashCode(){return s.id*31+s.window;}
}
